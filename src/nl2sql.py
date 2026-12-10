"""
nl2sql.py
Natural-Language-to-SQL Engine and Data-Grounded HR Copilot pipeline.

Workflow:
1. Understand the user's natural-language HR analytics question (with multi-turn context).
2. Generate a read-only SQLite SQL query (via optional OpenAI/Gemini LLM when configured,
   or the deterministic Semantic SQL engine offline/by default).
3. Validate & execute the SQL query strictly in read-only mode against hr_analytics.db
   with an explicit table allowlist ('employees' + declared CTEs).
4. Build an appropriate Plotly visualization or table representation.
5. Explain the exact findings in clear, executive English and verify LLM numerical consistency
   against the returned SQL result rows.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Set, Tuple

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go

from src.database import UnsafeSQLError, execute_read_only_query, get_schema_summary


SUGGESTED_QUESTIONS: List[str] = [
    "Which department has the highest attrition?",
    "How does job satisfaction relate to employee turnover?",
    "What is the average tenure across departments?",
    "Which age group reports the highest turnover?",
    "Compare attrition across job roles.",
    "What are the top factors associated with turnover?",
]


@dataclass
class ChatbotResponse:
    """Structured response returned by the HR Analytics NL-to-SQL engine."""

    question: str
    sql: str
    executed_sql: str
    data: pd.DataFrame
    explanation: str
    chart_type: str  # "bar", "horizontal_bar", "metric", "table"
    figure: Optional[go.Figure]
    engine_used: str  # "semantic-sql" | "openai" | "gemini"
    caveats: List[str]
    error: Optional[str] = None


# Dimension metadata: (column_name, human_label, keywords, default_order_col)
DIMENSION_CATALOG: List[Tuple[str, str, List[str], Optional[str]]] = [
    ("department", "Department", ["department", "departments", "dept", "business unit", "team"], None),
    ("sector", "Sector", ["sector", "sectors", "industry", "industries"], None),
    ("job_title", "Job Role", ["job role", "job roles", "role", "roles", "job title", "job titles", "position"], None),
    ("age_band", "Age Group", ["age group", "age band", "age", "ages", "young", "older"], "estimated_age_years"),
    ("gender", "Gender", ["gender", "male", "female", "men", "women"], None),
    ("marital_status", "Marital Status", ["marital", "married", "single", "divorced"], None),
    ("academic_degree", "Academic Degree", ["degree", "education", "qualification", "bachelor", "master", "phd"], None),
    ("monthly_salary_band", "Monthly Salary Band", ["salary", "pay", "wage", "compensation band", "income", "sar"], "estimated_salary_sar"),
    ("tenure_last_org_band", "Tenure Band", ["tenure", "years at", "last organization", "stay", "longevity"], "estimated_tenure_years"),
    ("total_experience_band", "Total Experience Band", ["experience", "career stage", "years of experience"], "estimated_total_exp_years"),
    ("payment_overtime", "Overtime Payment Status", ["overtime", "unpaid", "paid overtime", "extra hours"], None),
    ("job_satisfaction", "Job Satisfaction", ["job satisfaction", "satisfaction", "satisfied"], "job_satisfaction_score"),
    ("work_life_balance", "Work-Life Balance", ["work-life", "work life", "balance", "wlb"], "work_life_balance_score"),
    ("environment_satisfaction", "Environment Satisfaction", ["environment", "workplace environment"], "environment_satisfaction_score"),
    ("business_travel", "Business Travel", ["travel", "business travel"], None),
    ("training_programs_last_3yrs", "Training Programs (Last 3 Yrs)", ["training", "trainings", "courses", "upskilling"], None),
    ("useful_training_programs", "Training Utility", ["useful training", "training useful"], None),
    ("recognition", "Managerial Recognition", ["recognition", "recognized", "appreciated"], None),
    ("deserved_promotion", "Deserved Promotion", ["promotion", "promotions", "promoted"], None),
    ("compensation_satisfaction", "Compensation Satisfaction", ["pay satisfaction", "compensation satisfaction", "reward"], None),
    ("distance_to_work", "Commute Distance", ["distance", "commute"], None),
    ("physical_stress", "Physical Stress", ["physical stress", "stress"], "physical_stress_score"),
    ("psychological_exhaustion", "Psychological Exhaustion", ["exhaustion", "burnout", "psychological"], "psychological_exhaustion_score"),
    ("health_issues", "Health Issues", ["health"], None),
    ("job_support", "Job Support", ["support", "manager support"], "job_support_score"),
    ("emotional_commitment", "Emotional Commitment", ["commitment"], "emotional_commitment_score"),
    ("job_engagement", "Job Engagement", ["engagement", "engaged"], "job_engagement_score"),
    ("job_stability", "Job Stability", ["stability", "job security"], None),
    ("job_opportunities", "External Job Opportunities", ["opportunities", "job market"], None),
    ("bonus", "Bonus Eligibility", ["bonus", "bonuses"], None),
    ("medical_insurance", "Medical Insurance", ["insurance", "medical insurance"], None),
]

KNOWN_DEPARTMENTS = [
    "Administration",
    "Teaching",
    "Patient Affairs",
    "Customer Service",
    "Sales",
    "Processes",
    "Accounting",
    "Human Resources",
    "Public Relations",
    "Safety & Security",
    "Technical Support",
    "Information Technology",
    "Marketing",
    "Banking Operations",
    "Legal Affairs",
    "Production",
    "Training",
    "Treasury",
    "Studies & Design",
    "Medical Service",
    "Engineering",
]


def _normalize_history(
    conversation_history: Optional[List[Dict[str, str]]],
    previous_question: Optional[str],
) -> List[Dict[str, str]]:
    """Normalize conversation history into a clean chronological list of turn dicts."""
    if conversation_history:
        cleaned: List[Dict[str, str]] = []
        for turn in conversation_history:
            if isinstance(turn, dict) and turn.get("question"):
                cleaned.append(
                    {
                        "question": str(turn.get("question", "")),
                        "sql": str(turn.get("sql", "")),
                        "explanation": str(turn.get("explanation", "")),
                    }
                )
        return cleaned
    if previous_question and previous_question.strip():
        return [{"question": previous_question.strip(), "sql": "", "explanation": ""}]
    return []


def _extract_filter_clauses_dict(q_lower: str, target_dim: Optional[str]) -> Dict[str, str]:
    """Detect explicit entity filters mentioned in a question keyed by column name."""
    filters: Dict[str, str] = {}

    if target_dim != "department":
        for dept in KNOWN_DEPARTMENTS:
            if dept.lower() in q_lower:
                filters["department"] = f"department = '{dept}'"
                break

    if target_dim != "gender":
        if re.search(r"\bfemales?\b|\bwomen\b", q_lower):
            filters["gender"] = "gender = 'Female'"
        elif re.search(r"\bmales?\b|\bmen\b", q_lower):
            filters["gender"] = "gender = 'Male'"

    if "unpaid overtime" in q_lower and target_dim != "payment_overtime":
        filters["payment_overtime"] = "payment_overtime = 'Unpaid Overtime'"

    if re.search(r"\b(only leavers|among leavers|who left)\b", q_lower):
        filters["is_attrition"] = "is_attrition = 1"

    return filters


def _extract_where_filters(q_lower: str, target_dim: Optional[str]) -> Tuple[str, List[str]]:
    """Detect explicit entity filters mentioned in the question."""
    fdict = _extract_filter_clauses_dict(q_lower, target_dim=target_dim)
    if not fdict:
        return "", []
    clauses = list(fdict.values())
    return "WHERE " + " AND ".join(clauses), clauses


def _detect_limit(q_lower: str) -> Optional[int]:
    match = re.search(r"\btop\s+(\d+)\b", q_lower)
    if match:
        return max(1, min(50, int(match.group(1))))
    return None


def _detect_dimension(q_lower: str) -> Optional[Tuple[str, str, Optional[str]]]:
    """Match the primary grouping dimension from a lowercase question."""
    for col, label, keywords, order_col in DIMENSION_CATALOG:
        for kw in keywords:
            if re.search(rf"\b{re.escape(kw)}\b", q_lower):
                return (col, label, order_col)
    return None


def _build_top_factors_sql(where_sql: str) -> str:
    """
    Build a read-only SQL query measuring attrition-rate spread (max - min)
    across 11 key workplace and sentiment dimensions in SQLite.
    """
    factor_defs = [
        ("Job Satisfaction", "job_satisfaction"),
        ("Work-Life Balance", "work_life_balance"),
        ("Training Programs (3 Yrs)", "training_programs_last_3yrs"),
        ("Compensation Satisfaction", "compensation_satisfaction"),
        ("Deserved Promotion", "deserved_promotion"),
        ("Recognition", "recognition"),
        ("Environment Satisfaction", "environment_satisfaction"),
        ("Psychological Exhaustion", "psychological_exhaustion"),
        ("Distance to Work", "distance_to_work"),
        ("Overtime Payment", "payment_overtime"),
        ("Business Travel", "business_travel"),
    ]
    subqueries = []
    for label, col in factor_defs:
        subqueries.append(
            f"""
            SELECT
                '{label}' AS factor_name,
                ROUND(MAX(attr_rate) - MIN(attr_rate), 2) AS attrition_spread_pp,
                MAX(CASE WHEN rn_desc = 1 THEN category || ' (' || attr_rate || '%)' END) AS highest_risk_group,
                MAX(CASE WHEN rn_asc = 1 THEN category || ' (' || attr_rate || '%)' END) AS lowest_risk_group
            FROM (
                SELECT
                    COALESCE(NULLIF(TRIM({col}), ''), 'Unspecified') AS category,
                    ROUND(AVG(is_attrition) * 100.0, 2) AS attr_rate,
                    ROW_NUMBER() OVER (ORDER BY AVG(is_attrition) DESC, COUNT(*) DESC) AS rn_desc,
                    ROW_NUMBER() OVER (ORDER BY AVG(is_attrition) ASC, COUNT(*) DESC) AS rn_asc
                FROM employees
                {where_sql}
                GROUP BY COALESCE(NULLIF(TRIM({col}), ''), 'Unspecified')
                HAVING COUNT(*) >= 20
            )
            """
        )
    union_sql = "\nUNION ALL\n".join(subqueries)
    return (
        f"SELECT factor_name, attrition_spread_pp, highest_risk_group, lowest_risk_group\n"
        f"FROM (\n{union_sql}\n)\n"
        f"WHERE attrition_spread_pp IS NOT NULL\n"
        f"ORDER BY attrition_spread_pp DESC"
    )


def _build_dept_drivers_sql(where_sql: str = "", order_by_best: bool = False) -> str:
    """Compare eligible departments (N >= 20) on attrition and key workplace drivers."""
    direction = "ASC" if order_by_best else "DESC"
    return f"""
    SELECT
        department,
        COUNT(*) AS headcount,
        SUM(is_attrition) AS leavers,
        ROUND(AVG(is_attrition) * 100.0, 2) AS attrition_rate_pct,
        ROUND(AVG(job_satisfaction_score), 2) AS avg_satisfaction_score,
        ROUND(AVG(estimated_salary_sar), 0) AS avg_estimated_salary_sar,
        ROUND(AVG(CASE WHEN payment_overtime = 'Unpaid Overtime' THEN 1.0 ELSE 0.0 END) * 100.0, 1) AS unpaid_ot_pct,
        ROUND(AVG(has_recognition) * 100.0, 1) AS recognition_pct
    FROM employees
    {where_sql}
    GROUP BY department
    HAVING COUNT(*) >= 20
    ORDER BY attrition_rate_pct {direction}, headcount DESC
    """.strip()


def _infer_context_from_history(
    history: List[Dict[str, str]],
) -> Tuple[Optional[Tuple[str, str, Optional[str]]], Dict[str, str]]:
    """
    Scan conversation history (most recent turn first) to recover the latest
    grouping dimension and active entity filters for multi-turn follow-ups.
    """
    inherited_dim: Optional[Tuple[str, str, Optional[str]]] = None
    inherited_filters: Dict[str, str] = {}

    for turn in reversed(history):
        q_hist = turn["question"].lower()
        if inherited_dim is None:
            dim = _detect_dimension(q_hist)
            if dim is not None:
                inherited_dim = dim
            elif any(kw in q_hist for kw in ["who", "cooked", "aura", "department"]):
                inherited_dim = ("department", "Department", None)

        turn_filters = _extract_filter_clauses_dict(
            q_hist, target_dim=inherited_dim[0] if inherited_dim else None
        )
        for k, v in turn_filters.items():
            inherited_filters.setdefault(k, v)

    return inherited_dim, inherited_filters


def plan_sql_deterministic(
    question: str,
    previous_question: Optional[str] = None,
    conversation_history: Optional[List[Dict[str, str]]] = None,
) -> Tuple[str, str, List[str]]:
    """
    Deterministic Semantic NL-to-SQL Planner with full multi-turn follow-up context.
    Returns (sql_query, suggested_chart_type, caveats).
    """
    q_lower = question.lower().strip()
    history = _normalize_history(conversation_history, previous_question)
    caveats: List[str] = []

    is_followup = bool(history) and any(
        re.search(p, q_lower)
        for p in [
            r"\bwhy\b",
            r"\bthey\b",
            r"\bthem\b",
            r"\bthose\b",
            r"\bthat\b",
            r"\bhow come\b",
            r"\bexplain\b",
            r"\bwhat about\b",
            r"\bhow about\b",
            r"\band for\b",
            r"\bonly\b",
            r"\bbreak (?:it|that) down\b",
            r"\bfilter\b",
            r"\bsame\b",
        ]
    )

    slang_loss = any(
        kw in q_lower
        for kw in ["lost aura", "losing aura", "cooked", "down bad", "taking l", "fumbled", "who bounced", "who left", "who quit"]
    )
    slang_win = any(
        kw in q_lower
        for kw in ["got aura", "high aura", "aura points", "locked in", "winning", "most aura", "best aura"]
    )

    inherited_dim, inherited_filters = _infer_context_from_history(history) if is_followup else (None, {})

    # 1. "Why" follow-up when conversation context points to departments
    if is_followup and (
        "why" in q_lower or "how come" in q_lower or "explain" in q_lower
    ) and inherited_dim and inherited_dim[0] == "department":
        current_filters = _extract_filter_clauses_dict(q_lower, target_dim="department")
        merged_filters = {**inherited_filters, **current_filters}
        merged_filters.pop("department", None)
        where_sql = ("WHERE " + " AND ".join(merged_filters.values())) if merged_filters else ""
        sql = _build_dept_drivers_sql(
            where_sql=where_sql,
            order_by_best=("got aura" in q_lower or "locked in" in q_lower or "lowest" in q_lower),
        )
        caveats.append(
            "Restricted to eligible departments (N >= 20) to compare satisfaction, pay, unpaid overtime, and recognition."
        )
        return sql, "horizontal_bar", caveats

    # 2. Top factors associated with turnover / standalone "why" questions
    if any(
        kw in q_lower
        for kw in [
            "top factor",
            "top driver",
            "associated with turnover",
            "associated with attrition",
            "biggest driver",
            "main driver",
            "main reason",
            "key factor",
            "what drives attrition",
            "what causes attrition",
        ]
    ) or (re.search(r"\bwhy\b", q_lower) and _detect_dimension(q_lower) is None):
        current_filters = _extract_filter_clauses_dict(q_lower, target_dim=None)
        merged_filters = {**inherited_filters, **current_filters} if is_followup else current_filters
        where_sql = ("WHERE " + " AND ".join(merged_filters.values())) if merged_filters else ""
        sql = _build_top_factors_sql(where_sql)
        caveats.append(
            "Descriptive survey associations (spread across groups with N >= 20) do not prove causation."
        )
        return sql, "horizontal_bar", caveats

    # 3. Department risk classification / risk tier
    if ("risk" in q_lower and "department" in q_lower) or "insufficient sample" in q_lower:
        sql = """
        WITH company_avg AS (
            SELECT AVG(is_attrition) * 100.0 AS avg_rate FROM employees
        ),
        dept_stats AS (
            SELECT
                department,
                COUNT(*) AS headcount,
                SUM(is_attrition) AS leavers,
                ROUND(AVG(is_attrition) * 100.0, 2) AS attrition_rate_pct
            FROM employees
            GROUP BY department
        ),
        eligible AS (
            SELECT
                d.department,
                CASE
                    WHEN d.attrition_rate_pct > c.avg_rate + 5.0 THEN 'High Risk'
                    WHEN d.attrition_rate_pct < c.avg_rate - 5.0 THEN 'Low Risk'
                    ELSE 'Medium Risk'
                END AS risk_classification
            FROM dept_stats d
            CROSS JOIN company_avg c
            GROUP BY d.department, d.headcount, d.attrition_rate_pct, c.avg_rate
            HAVING d.headcount >= 20
        )
        SELECT
            d.department,
            d.headcount,
            d.leavers,
            d.attrition_rate_pct,
            CASE WHEN d.headcount < 20 THEN 1 ELSE 0 END AS small_sample,
            COALESCE(e.risk_classification, 'Insufficient Sample') AS risk_classification
        FROM dept_stats d
        LEFT JOIN eligible e ON d.department = e.department
        ORDER BY small_sample ASC, d.attrition_rate_pct DESC, d.headcount DESC
        """.strip()
        caveats.append("Departments with fewer than 20 respondents are classified as 'Insufficient Sample'.")
        return sql, "horizontal_bar", caveats

    # 4. Detect target dimension(s)
    primary_dim = _detect_dimension(q_lower)

    # Follow-up filter refinement (e.g., "what about female employees?" after a department query)
    if is_followup and inherited_dim is not None:
        if primary_dim is None:
            primary_dim = inherited_dim
        elif primary_dim[0] == "gender" and re.search(r"\b(only|for|what about|how about|and for)\b", q_lower):
            # User is filtering the previous dimension by gender rather than grouping by gender
            primary_dim = inherited_dim

    # Casual "who ..." without explicit dimension maps to department
    if primary_dim is None and (slang_loss or slang_win or re.search(r"\bwho\b", q_lower)):
        primary_dim = ("department", "Department", None)

    wants_tenure = any(w in q_lower for w in ["average tenure", "avg tenure", "mean tenure", "tenure across"])
    wants_salary = any(w in q_lower for w in ["average salary", "avg salary", "mean salary", "pay across"])
    wants_satisfaction = any(w in q_lower for w in ["average satisfaction", "avg satisfaction", "satisfaction score"])
    wants_lowest = slang_win or any(w in q_lower for w in ["lowest", "least", "minimum", "best retention"])
    wants_highest = slang_loss or any(w in q_lower for w in ["highest", "most", "maximum", "worst", "top"])

    if wants_tenure and "department" in q_lower:
        primary_dim = ("department", "Department", None)
    elif wants_salary and "department" in q_lower:
        primary_dim = ("department", "Department", None)

    # 5. Macro KPI / single-value summary if no grouping dimension matched
    if primary_dim is None:
        where_sql, _ = _extract_where_filters(q_lower, target_dim=None)
        sql = f"""
        SELECT
            COUNT(*) AS total_headcount,
            SUM(is_attrition) AS total_leavers,
            COUNT(*) - SUM(is_attrition) AS total_retained,
            ROUND(AVG(is_attrition) * 100.0, 2) AS attrition_rate_pct,
            ROUND(AVG(estimated_tenure_years), 2) AS avg_estimated_tenure_years,
            ROUND(AVG(estimated_salary_sar), 0) AS avg_estimated_salary_sar,
            ROUND(AVG(job_satisfaction_score), 2) AS avg_satisfaction_score
        FROM employees
        {where_sql}
        """.strip()
        caveats.append("Salary and tenure averages are bracket-midpoint approximations (data/METHODOLOGY.md).")
        return sql, "metric", caveats

    dim_col, _, order_col = primary_dim
    current_filters = _extract_filter_clauses_dict(q_lower, target_dim=dim_col)
    if is_followup:
        merged_filters = {**inherited_filters, **current_filters}
        merged_filters.pop(dim_col, None)
    else:
        merged_filters = current_filters
    where_sql = ("WHERE " + " AND ".join(merged_filters.values())) if merged_filters else ""

    if is_followup and merged_filters:
        caveats.append("Applied follow-up context filters: " + ", ".join(merged_filters.values()) + ".")

    limit_n = _detect_limit(q_lower)

    if dim_col == "department":
        having_clause = ""
        sample_expr = "CASE WHEN COUNT(*) < 20 THEN 'Insufficient Sample (<20)' ELSE 'Eligible (N>=20)' END AS sample_status,"
        caveats.append("Departments with N < 20 are flagged as Insufficient Sample (<20) to prevent small-sample bias.")
    elif dim_col == "job_title":
        having_clause = "HAVING COUNT(*) >= 5" if limit_n is None else ""
        sample_expr = ""
        caveats.append("Job role comparison focuses on roles with at least 5 survey respondents to avoid 1-person distortion.")
    else:
        having_clause = ""
        sample_expr = ""

    if wants_tenure:
        order_sql = "avg_estimated_tenure_years ASC" if wants_lowest else "avg_estimated_tenure_years DESC"
        caveats.append("Tenure uses interval midpoints and reflects tenure at the last organization left.")
    elif wants_salary:
        order_sql = "avg_estimated_salary_sar ASC" if wants_lowest else "avg_estimated_salary_sar DESC"
        caveats.append("Salary figures use standardized SAR bracket midpoints.")
    elif wants_satisfaction:
        order_sql = "avg_satisfaction_score ASC" if wants_lowest else "avg_satisfaction_score DESC"
    elif wants_highest:
        if dim_col == "department":
            order_sql = "CASE WHEN COUNT(*) >= 20 THEN 0 ELSE 1 END ASC, attrition_rate_pct DESC, headcount DESC"
        else:
            order_sql = "attrition_rate_pct DESC, headcount DESC"
    elif wants_lowest:
        if dim_col == "department":
            order_sql = "CASE WHEN COUNT(*) >= 20 THEN 0 ELSE 1 END ASC, attrition_rate_pct ASC, headcount DESC"
        else:
            order_sql = "attrition_rate_pct ASC, headcount DESC"
    elif order_col:
        order_sql = f"{order_col} ASC"
    else:
        order_sql = "attrition_rate_pct DESC, headcount DESC"

    limit_sql = f"\nLIMIT {limit_n}" if limit_n else ""

    sql = f"""
    SELECT
        {dim_col},
        COUNT(*) AS headcount,
        SUM(is_attrition) AS leavers,
        COUNT(*) - SUM(is_attrition) AS retained,
        ROUND(AVG(is_attrition) * 100.0, 2) AS attrition_rate_pct,
        ROUND(AVG(estimated_tenure_years), 2) AS avg_estimated_tenure_years,
        ROUND(AVG(estimated_salary_sar), 0) AS avg_estimated_salary_sar,
        {sample_expr}
        ROUND(AVG(job_satisfaction_score), 2) AS avg_satisfaction_score
    FROM employees
    {where_sql}
    GROUP BY {dim_col}
    {having_clause}
    ORDER BY {order_sql}{limit_sql}
    """.strip()

    sql = "\n".join(line for line in sql.splitlines() if line.strip())

    chart_type = "horizontal_bar" if dim_col in {"department", "sector", "job_title"} else "bar"
    if dim_col == "tenure_last_org_band":
        caveats.append(
            "Tenure for non-leavers may be ambiguous (Question 7 asks tenure at the last organization left)."
        )
    return sql, chart_type, caveats


def _call_openai_chat(
    api_key: str,
    system_prompt: str,
    user_prompt: str,
    model: str = "gpt-4o-mini",
) -> str:
    """Call OpenAI Chat Completions API via standard library urllib."""
    url = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1") + "/chat/completions"
    payload = {
        "model": model,
        "temperature": 0.0,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    return body["choices"][0]["message"]["content"].strip()


def _call_gemini_chat(
    api_key: str,
    system_prompt: str,
    user_prompt: str,
    model: str = "gemini-2.5-flash",
) -> str:
    """Call Google Gemini generateContent API via standard library urllib."""
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model}:generateContent?key={api_key}"
    )
    payload = {
        "system_instruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"parts": [{"text": user_prompt}]}],
        "generationConfig": {"temperature": 0.0},
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    return body["candidates"][0]["content"]["parts"][0]["text"].strip()


def _format_conversation_context(history: List[Dict[str, str]], max_turns: int = 5) -> str:
    """Format recent conversation turns for LLM multi-turn context."""
    if not history:
        return ""
    recent = history[-max_turns:]
    lines = ["Prior Conversation Context (most recent last):"]
    for idx, turn in enumerate(recent, start=1):
        lines.append(f"Turn {idx} Question: {turn['question']}")
        if turn.get("sql"):
            compact_sql = " ".join(turn["sql"].split())[:320]
            lines.append(f"Turn {idx} SQL: {compact_sql}")
        if turn.get("explanation"):
            lines.append(f"Turn {idx} Finding: {turn['explanation'][:240]}")
    return "\n".join(lines)


def generate_sql_with_llm(
    question: str,
    provider: str,
    api_key: str,
    db_path: Optional[str] = None,
    conversation_history: Optional[List[Dict[str, str]]] = None,
) -> str:
    """Ask the configured LLM to translate the question into a single SQLite SELECT query."""
    schema_text = get_schema_summary(db_path)
    system_prompt = (
        "You are a senior HR Data Analyst writing SQLite SQL.\n"
        "Return ONLY a single valid SQLite SELECT or WITH query—no markdown, no explanation.\n"
        "Rules:\n"
        "1. Query ONLY the approved table `employees` (or CTEs derived from `employees`).\n"
        "2. Never use INSERT, UPDATE, DELETE, DROP, ALTER, CREATE, PRAGMA, or multiple statements.\n"
        "3. Always include COUNT(*) AS headcount, SUM(is_attrition) AS leavers, and "
        "ROUND(AVG(is_attrition) * 100.0, 2) AS attrition_rate_pct when aggregating attrition.\n"
        "4. Use exact column names and categorical values from the schema.\n"
        "5. For department-level risk or highest attrition, include a sample threshold check "
        "(e.g., flag COUNT(*) < 20 or order N >= 20 reliable departments first).\n"
        "6. If prior conversation turns are provided, resolve follow-up references (e.g., 'why', 'them', "
        "'filter to female') using that conversation context.\n\n"
        f"{schema_text}"
    )
    history_block = _format_conversation_context(conversation_history or [])
    user_prompt = f"{history_block}\n\nCurrent Question: {question}" if history_block else question

    if provider == "openai":
        return _call_openai_chat(api_key, system_prompt, user_prompt)
    if provider == "gemini":
        return _call_gemini_chat(api_key, system_prompt, user_prompt)
    raise ValueError(f"Unsupported LLM provider: {provider}")


def verify_explanation_numerical_consistency(
    explanation: str,
    df: pd.DataFrame,
    question: str = "",
) -> Tuple[bool, List[float]]:
    """
    Verify that numbers cited in an LLM-generated explanation exist in (or are
    directly derived from) the returned SQL DataFrame or the user's question.
    Returns (is_consistent, ungrounded_numbers).
    """
    if not explanation or df.empty:
        return True, []

    grounded: Set[float] = set()
    # Allow row count and common structural thresholds / scales
    grounded.update({float(len(df)), 3.0, 20.0, 100.0})

    # Extract numbers appearing in the user's question (e.g. "top 5", "N >= 20")
    for match in re.findall(r"\b\d+(?:,\d{3})*(?:\.\d+)?\b", question):
        grounded.add(float(match.replace(",", "")))

    # Extract all numeric values and column sums / spreads from df
    for col in df.columns:
        if pd.api.types.is_numeric_dtype(df[col]):
            series = pd.to_numeric(df[col], errors="coerce").dropna()
            if series.empty:
                continue
            vals = series.tolist()
            for v in vals:
                fv = float(v)
                grounded.add(fv)
                grounded.add(round(fv, 0))
                grounded.add(round(fv, 1))
                grounded.add(round(fv, 2))
            total = float(series.sum())
            grounded.add(total)
            grounded.add(round(total, 1))
            grounded.add(round(total, 2))
            spread = float(series.max() - series.min())
            grounded.add(spread)
            grounded.add(round(spread, 1))
            grounded.add(round(spread, 2))
        else:
            # Extract numbers embedded inside formatted strings (e.g. "Not satisfied (58.36%)")
            for cell in df[col].dropna().astype(str):
                for match in re.findall(r"\b\d+(?:,\d{3})*(?:\.\d+)?\b", cell):
                    grounded.add(float(match.replace(",", "")))

    # Remove trivial list-numbering prefixes ("1. ", "2. ") before scanning explanation
    cleaned_exp = re.sub(r"(?m)^\s*\d+\.\s+", "", explanation)
    # Remove explicit scale expressions like "/ 3" or "out of 3"
    cleaned_exp = re.sub(r"/\s*3(?:\.0+)?\b", "", cleaned_exp)

    ungrounded: List[float] = []
    for match in re.findall(r"-?\d+(?:,\d{3})*(?:\.\d+)?", cleaned_exp):
        num = abs(float(match.replace(",", "")))
        # Allow small 1..5 ranking ordinals only when tiny, otherwise require match within rounding tolerance
        matched = any(
            abs(num - g) <= (1.0 if abs(g) >= 100 else 0.15)
            for g in grounded
        )
        if not matched:
            ungrounded.append(float(match.replace(",", "")))

    return (len(ungrounded) == 0), ungrounded


def build_plotly_figure(df: pd.DataFrame, chart_type: str, question: str) -> Optional[go.Figure]:
    """Generate a clean Plotly chart tailored to the SQL result DataFrame."""
    if df.empty or chart_type in ("metric", "table"):
        return None

    str_cols = [c for c in df.columns if df[c].dtype == "object" or pd.api.types.is_string_dtype(df[c])]
    num_cols = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c])]

    if not str_cols or not num_cols:
        return None

    dim_col = str_cols[0]
    preferred_metrics = [
        "attrition_spread_pp",
        "attrition_rate_pct",
        "avg_estimated_tenure_years",
        "avg_estimated_salary_sar",
        "avg_satisfaction_score",
        "headcount",
    ]
    metric_col = next((m for m in preferred_metrics if m in num_cols), num_cols[0])

    plot_df = df.head(20).copy()
    color_col = "risk_classification" if "risk_classification" in plot_df.columns else (
        "sample_status" if "sample_status" in plot_df.columns else None
    )

    color_map = {
        "High Risk": "#C4685B",
        "Medium Risk": "#D4A359",
        "Low Risk": "#4A6B5D",
        "Insufficient Sample": "#B9B6AE",
        "Eligible (N>=20)": "#4A6B5D",
        "Insufficient Sample (<20)": "#B9B6AE",
    }

    if chart_type == "horizontal_bar" or len(plot_df) > 8:
        plot_df = plot_df.iloc[::-1]
        fig = px.bar(
            plot_df,
            x=metric_col,
            y=dim_col,
            orientation="h",
            color=color_col,
            color_discrete_map=color_map if color_col else None,
            color_discrete_sequence=["#4A6B5D"] if not color_col else None,
            text=metric_col,
            hover_data=[c for c in ["headcount", "leavers", "attrition_rate_pct"] if c in plot_df.columns],
        )
        fig.update_layout(height=max(240, min(380, len(plot_df) * 22 + 60)))
    else:
        fig = px.bar(
            plot_df,
            x=dim_col,
            y=metric_col,
            color=color_col,
            color_discrete_map=color_map if color_col else None,
            color_discrete_sequence=["#4A6B5D"] if not color_col else None,
            text=metric_col,
            hover_data=[c for c in ["headcount", "leavers", "attrition_rate_pct"] if c in plot_df.columns],
        )
        fig.update_layout(height=230)

    nice_y = {
        "attrition_rate_pct": "Attrition Rate (%)",
        "attrition_spread_pp": "Turnover Spread (pp)",
        "avg_estimated_tenure_years": "Avg Tenure (yrs)",
        "avg_estimated_salary_sar": "Avg Salary (SAR)",
        "avg_satisfaction_score": "Avg Satisfaction (/3)",
        "headcount": "Employees",
    }.get(metric_col, metric_col.replace("_", " ").title())

    fig.update_traces(textposition="outside")
    fig.update_layout(
        plot_bgcolor="#FFFFFF",
        paper_bgcolor="#FFFFFF",
        font=dict(color="#242423", size=11),
        margin=dict(l=8, r=16, t=18, b=8),
        legend_title_text="",
        xaxis_title="" if chart_type != "horizontal_bar" and len(plot_df) <= 8 else nice_y,
        yaxis_title=nice_y if chart_type != "horizontal_bar" and len(plot_df) <= 8 else "",
    )
    return fig


def explain_result_from_data(
    question: str,
    df: pd.DataFrame,
    caveats: List[str],
    provider: str = "built-in",
    api_key: Optional[str] = None,
    conversation_history: Optional[List[Dict[str, str]]] = None,
) -> str:
    """
    Generate an executive plain-English explanation grounded strictly in the executed SQL rows.
    If an LLM produces ungrounded numbers, rejects it and falls back to the deterministic summary.
    """
    if df.empty:
        return "The SQL query returned 0 matching rows in `hr_analytics.db`. Try broadening your filters or question."

    if provider in ("openai", "gemini") and api_key:
        try:
            preview_csv = df.head(25).to_csv(index=False)
            history_block = _format_conversation_context(conversation_history or [], max_turns=3)
            sys_prompt = (
                "You are an enterprise HR Analytics Copilot writing concise executive summaries.\n"
                "STRICT GROUNDING RULE: Cite ONLY numbers and categories present in the provided SQL result table. "
                "Do not invent, extrapolate, or assume external facts. Keep the answer clear and objective in 2-4 sentences."
            )
            usr_prompt = (
                f"{history_block}\n\nQuestion: {question}\n\nSQL Result Table:\n{preview_csv}"
                if history_block
                else f"Question: {question}\n\nSQL Result Table:\n{preview_csv}"
            )
            llm_text = (
                _call_openai_chat(api_key, sys_prompt, usr_prompt)
                if provider == "openai"
                else _call_gemini_chat(api_key, sys_prompt, usr_prompt)
            )
            is_consistent, ungrounded = verify_explanation_numerical_consistency(
                llm_text, df, question=question
            )
            if is_consistent:
                return llm_text
            caveats.append(
                f"LLM explanation rejected by numerical consistency verifier (ungrounded values: {ungrounded}); "
                "displayed verified data-grounded summary instead."
            )
        except Exception:
            caveats.append("LLM explanation unavailable; displayed verified data-grounded summary instead.")

    # Deterministic data-grounded summary
    if len(df) == 1 and "total_headcount" in df.columns:
        r = df.iloc[0]
        parts = [
            f"Across **{int(r['total_headcount']):,}** matching employees, **{int(r['total_leavers']):,}** "
            f"reported attrition (**{r['attrition_rate_pct']}%**), while **{int(r['total_retained']):,}** were retained."
        ]
        if "avg_estimated_tenure_years" in df.columns:
            parts.append(
                f"Estimated average tenure is **{r['avg_estimated_tenure_years']} years** and "
                f"estimated average monthly pay is **SAR {float(r['avg_estimated_salary_sar']):,.0f}**."
            )
        return " ".join(parts)

    if "factor_name" in df.columns and "attrition_spread_pp" in df.columns:
        top3 = df.head(3)
        highlights = [
            f"**{row['factor_name']}** ({row['attrition_spread_pp']} pp spread: "
            f"{row['highest_risk_group']} vs. {row['lowest_risk_group']})"
            for _, row in top3.iterrows()
        ]
        return (
            "The strongest factors associated with employee turnover (ranked by attrition-rate spread "
            "across groups with N >= 20) are: " + "; ".join(highlights) + "."
        )

    dim_col = df.columns[0]
    if "unpaid_ot_pct" in df.columns and "recognition_pct" in df.columns and dim_col == "department":
        best = df.sort_values("attrition_rate_pct", ascending=True).iloc[0]
        worst = df.sort_values("attrition_rate_pct", ascending=False).iloc[0]
        return (
            f"Among eligible departments (N >= 20), **{best['department']}** records the lowest attrition at "
            f"**{best['attrition_rate_pct']}%** with **{best['avg_satisfaction_score']}/3** satisfaction, "
            f"**{best['recognition_pct']}%** recognition, and **{best['unpaid_ot_pct']}%** unpaid overtime. "
            f"By contrast, **{worst['department']}** records **{worst['attrition_rate_pct']}%** attrition, "
            f"**{worst['avg_satisfaction_score']}/3** satisfaction, and **{worst['unpaid_ot_pct']}%** unpaid overtime."
        )

    if "attrition_rate_pct" in df.columns and "headcount" in df.columns:
        if "tenure" in question.lower() and "avg_estimated_tenure_years" in df.columns:
            hi = df.sort_values("avg_estimated_tenure_years", ascending=False).iloc[0]
            lo = df.sort_values("avg_estimated_tenure_years", ascending=True).iloc[0]
            return (
                f"**{hi[dim_col]}** reports the longest estimated average tenure at "
                f"**{hi['avg_estimated_tenure_years']} years** (n={int(hi['headcount'])}), whereas "
                f"**{lo[dim_col]}** reports the shortest at **{lo['avg_estimated_tenure_years']} years** "
                f"(n={int(lo['headcount'])})."
            )

        if dim_col == "department" and (df["headcount"] >= 20).any():
            eligible = df[df["headcount"] >= 20]
            top_el = eligible.sort_values("attrition_rate_pct", ascending=False).iloc[0]
            low_el = eligible.sort_values("attrition_rate_pct", ascending=True).iloc[0]
            small_top = df[df["headcount"] < 20].sort_values("attrition_rate_pct", ascending=False)
            msg = (
                f"Among departments meeting the minimum sample threshold (**N >= 20**), **{top_el[dim_col]}** "
                f"reports the highest attrition at **{top_el['attrition_rate_pct']}%** ({int(top_el['leavers'])}/"
                f"{int(top_el['headcount'])}), while **{low_el[dim_col]}** reports the lowest at "
                f"**{low_el['attrition_rate_pct']}%** ({int(low_el['leavers'])}/{int(low_el['headcount'])})."
            )
            if not small_top.empty:
                s0 = small_top.iloc[0]
                msg += (
                    f" Smaller departments with N < 20 (such as **{s0[dim_col]}** at "
                    f"**{s0['attrition_rate_pct']}%**, n={int(s0['headcount'])}) are flagged as "
                    f"**Insufficient Sample** to prevent small-sample distortion."
                )
            return msg

        hi = df.sort_values("attrition_rate_pct", ascending=False).iloc[0]
        lo = df.sort_values("attrition_rate_pct", ascending=True).iloc[0]
        return (
            f"Across **{len(df)}** {dim_col.replace('_', ' ')} group(s), **{hi[dim_col]}** reports the "
            f"highest attrition rate at **{hi['attrition_rate_pct']}%** ({int(hi['leavers'])}/"
            f"{int(hi['headcount'])}), while **{lo[dim_col]}** reports the lowest at "
            f"**{lo['attrition_rate_pct']}%** ({int(lo['leavers'])}/{int(lo['headcount'])})."
        )

    return f"Query returned **{len(df)}** row(s) across columns: {', '.join(df.columns)}."


def answer_hr_question(
    question: str,
    provider: str = "built-in",
    api_key: Optional[str] = None,
    db_path: Optional[str] = None,
    previous_question: Optional[str] = None,
    conversation_history: Optional[List[Dict[str, str]]] = None,
) -> ChatbotResponse:
    """
    End-to-end NL-to-SQL Copilot pipeline:
    Question + Conversation History -> Read-only SQL -> SQLite execution -> Plotly chart -> Grounded explanation.
    """
    if not question or not question.strip():
        return ChatbotResponse(
            question=question,
            sql="",
            executed_sql="",
            data=pd.DataFrame(),
            explanation="Please enter an HR analytics question.",
            chart_type="table",
            figure=None,
            engine_used="semantic-sql",
            caveats=[],
            error="Empty question.",
        )

    history = _normalize_history(conversation_history, previous_question)
    engine_used = "semantic-sql"
    caveats: List[str] = []
    chart_type = "bar"
    sql = ""

    # 1. Optional LLM SQL generation (OpenAI / Gemini) gated by strict read-only SQL validator
    if provider in ("openai", "gemini") and api_key and api_key.strip():
        try:
            candidate_sql = generate_sql_with_llm(
                question,
                provider,
                api_key.strip(),
                db_path=db_path,
                conversation_history=history,
            )
            df, executed_sql = execute_read_only_query(candidate_sql, db_path=db_path)
            sql = candidate_sql
            engine_used = provider
            chart_type = "metric" if len(df) == 1 and len(df.columns) >= 3 else (
                "horizontal_bar" if len(df) > 8 else "bar"
            )
            figure = build_plotly_figure(df, chart_type, question)
            explanation = explain_result_from_data(
                question,
                df,
                caveats,
                provider=provider,
                api_key=api_key.strip(),
                conversation_history=history,
            )
            return ChatbotResponse(
                question=question,
                sql=sql,
                executed_sql=executed_sql,
                data=df,
                explanation=explanation,
                chart_type=chart_type,
                figure=figure,
                engine_used=engine_used,
                caveats=caveats,
            )
        except UnsafeSQLError as exc:
            caveats.append(
                f"LLM SQL blocked by security validator ({exc}); executed deterministic Semantic SQL instead."
            )
        except (sqlite3.Error, pd.errors.DatabaseError, urllib.error.URLError, Exception) as exc:
            caveats.append(
                f"LLM SQL execution fallback triggered ({type(exc).__name__}); executed deterministic Semantic SQL instead."
            )

    # 2. Deterministic Semantic SQL Engine (zero-API-key fallback / default)
    sql, chart_type, planner_caveats = plan_sql_deterministic(
        question,
        previous_question=previous_question,
        conversation_history=history,
    )
    caveats.extend(planner_caveats)

    df, executed_sql = execute_read_only_query(sql, db_path=db_path)
    figure = build_plotly_figure(df, chart_type, question)
    explanation = explain_result_from_data(question, df, caveats)

    return ChatbotResponse(
        question=question,
        sql=sql,
        executed_sql=executed_sql,
        data=df,
        explanation=explanation,
        chart_type=chart_type,
        figure=figure,
        engine_used=engine_used,
        caveats=caveats,
    )
