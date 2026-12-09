"""
nl2sql.py
Natural-Language-to-SQL Engine and Data-Grounded HR Chatbot pipeline.

Workflow:
1. Understand the user's natural-language HR analytics question.
2. Generate a read-only SQLite SQL query (via LLM API when configured, or
   deterministic semantic SQL planner offline/by default).
3. Validate & execute the SQL query strictly in read-only mode against hr_analytics.db.
4. Build an appropriate chart specification (Plotly-ready) or table representation.
5. Explain the exact findings in plain English using ONLY observed SQL output.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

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


def _extract_where_filters(q_lower: str, target_dim: Optional[str]) -> Tuple[str, List[str]]:
    """Detect explicit entity filters mentioned in the question."""
    clauses: List[str] = []
    notes: List[str] = []

    if target_dim != "department":
        for dept in KNOWN_DEPARTMENTS:
            if dept.lower() in q_lower:
                clauses.append(f"department = '{dept}'")
                notes.append(f"department = {dept}")
                break

    if target_dim != "gender":
        if re.search(r"\bfemales?\b|\bwomen\b", q_lower):
            clauses.append("gender = 'Female'")
            notes.append("gender = Female")
        elif re.search(r"\bmales?\b|\bmen\b", q_lower):
            clauses.append("gender = 'Male'")
            notes.append("gender = Male")

    if "unpaid overtime" in q_lower and target_dim != "payment_overtime":
        clauses.append("payment_overtime = 'Unpaid Overtime'")
        notes.append("payment_overtime = Unpaid Overtime")

    if re.search(r"\b(only leavers|among leavers|who left)\b", q_lower):
        clauses.append("is_attrition = 1")
        notes.append("attrition = Yes")

    if not clauses:
        return "", notes
    return "WHERE " + " AND ".join(clauses), notes


def _detect_limit(q_lower: str) -> Optional[int]:
    match = re.search(r"\btop\s+(\d+)\b", q_lower)
    if match:
        return max(1, min(50, int(match.group(1))))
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


def _build_dept_drivers_sql(order_by_best: bool = False) -> str:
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
    GROUP BY department
    HAVING COUNT(*) >= 20
    ORDER BY attrition_rate_pct {direction}, headcount DESC
    """.strip()


def plan_sql_deterministic(
    question: str, previous_question: Optional[str] = None
) -> Tuple[str, str, List[str]]:
    """
    Deterministic Semantic NL-to-SQL Planner with follow-up & casual slang support.
    Returns (sql_query, suggested_chart_type, caveats).
    """
    q_lower = question.lower().strip()
    prev_lower = (previous_question or "").lower().strip()
    caveats: List[str] = []

    is_followup = any(
        re.search(p, q_lower)
        for p in [r"\bwhy\b", r"\bthey\b", r"\bthem\b", r"\bthose\b", r"\bthat\b", r"\bhow come\b", r"\bexplain\b"]
    )
    slang_loss = any(
        kw in q_lower
        for kw in ["lost aura", "losing aura", "cooked", "down bad", "taking l", "fumbled", "who bounced", "who left", "who quit"]
    )
    slang_win = any(
        kw in q_lower
        for kw in ["got aura", "high aura", "aura points", "locked in", "winning", "most aura", "best aura"]
    )

    # 1. Special intent: "Why" follow-up on departments -> show department workplace drivers
    if is_followup and ("department" in prev_lower or "dept" in prev_lower or "cooked" in prev_lower or "aura" in prev_lower):
        sql = _build_dept_drivers_sql(order_by_best=("got aura" in q_lower or "locked in" in q_lower))
        caveats.append("Restricted to eligible departments (N >= 20) to compare satisfaction, pay, unpaid OT, and recognition.")
        return sql, "horizontal_bar", caveats

    # 2. Special intent: Top factors associated with turnover / "why" questions without specific dimension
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
    ) or (re.search(r"\bwhy\b", q_lower) and not any(kw in q_lower for _, _, kws, _ in DIMENSION_CATALOG for kw in kws)):
        where_sql, _ = _extract_where_filters(q_lower, target_dim=None)
        sql = _build_top_factors_sql(where_sql)
        caveats.append(
            "Descriptive survey associations (spread across groups with N >= 20) do not prove causation."
        )
        return sql, "horizontal_bar", caveats

    # 3. Special intent: Department risk classification / risk tier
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
    matched_dims: List[Tuple[str, str, Optional[str]]] = []
    for col, label, keywords, order_col in DIMENSION_CATALOG:
        for kw in keywords:
            if re.search(rf"\b{re.escape(kw)}\b", q_lower):
                matched_dims.append((col, label, order_col))
                break

    # Prioritize specific compound phrases (e.g., "job satisfaction" before "job")
    primary_dim = matched_dims[0] if matched_dims else None

    # If casual "who ..." or slang without explicit dimension, map cleanly to department
    if primary_dim is None and (slang_loss or slang_win or re.search(r"\bwho\b", q_lower)):
        primary_dim = ("department", "Department", None)

    # Metric intent detection
    wants_tenure = any(w in q_lower for w in ["average tenure", "avg tenure", "mean tenure", "tenure across"])
    wants_salary = any(w in q_lower for w in ["average salary", "avg salary", "mean salary", "pay across"])
    wants_satisfaction = any(w in q_lower for w in ["average satisfaction", "avg satisfaction", "satisfaction score"])
    wants_lowest = slang_win or any(w in q_lower for w in ["lowest", "least", "minimum", "best retention"])
    wants_highest = slang_loss or any(w in q_lower for w in ["highest", "most", "maximum", "worst", "top"])

    # If user explicitly asks "average tenure across departments", pick department as grouping dim
    if wants_tenure and "department" in q_lower:
        primary_dim = ("department", "Department", None)
    elif wants_salary and "department" in q_lower:
        primary_dim = ("department", "Department", None)

    # 4. Macro KPI / single-value summary if no grouping dimension matched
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
    where_sql, _ = _extract_where_filters(q_lower, target_dim=dim_col)
    limit_n = _detect_limit(q_lower)

    # Reliability filter / tag for high-cardinality dimensions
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

    # Clean up redundant blank lines inside SQL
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


def generate_sql_with_llm(
    question: str,
    provider: str,
    api_key: str,
    db_path: Optional[str] = None,
) -> str:
    """Ask the configured LLM to translate the question into a single SQLite SELECT query."""
    schema_text = get_schema_summary(db_path)
    system_prompt = (
        "You are a senior HR Data Analyst writing SQLite SQL.\n"
        "Return ONLY a single valid SQLite SELECT or WITH query—no markdown, no explanation.\n"
        "Rules:\n"
        "1. Query ONLY the table `employees`.\n"
        "2. Never use INSERT, UPDATE, DELETE, DROP, ALTER, CREATE, PRAGMA, or multiple statements.\n"
        "3. Always include COUNT(*) AS headcount, SUM(is_attrition) AS leavers, and "
        "ROUND(AVG(is_attrition) * 100.0, 2) AS attrition_rate_pct when aggregating attrition.\n"
        "4. Use exact column names and categorical values from the schema.\n"
        "5. For department-level risk or highest attrition, include a sample threshold check "
        "(e.g., flag COUNT(*) < 20 or order N >= 20 reliable departments first).\n\n"
        f"{schema_text}"
    )
    if provider == "openai":
        return _call_openai_chat(api_key, system_prompt, question)
    if provider == "gemini":
        return _call_gemini_chat(api_key, system_prompt, question)
    raise ValueError(f"Unsupported LLM provider: {provider}")


def build_plotly_figure(df: pd.DataFrame, chart_type: str, question: str) -> Optional[go.Figure]:
    """Generate a clean Plotly chart tailored to the SQL result DataFrame."""
    if df.empty or chart_type in ("metric", "table"):
        return None

    # Determine x / y columns safely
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

    nice_x = dim_col.replace("_", " ").title()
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
) -> str:
    """
    Generate a plain-English explanation grounded strictly in the executed SQL result rows.
    Never fabricates statistics outside `df`.
    """
    if df.empty:
        return "Zero cap: that query hit 0 matching rows in `hr_analytics.db` — try broadening your question."

    # Optional LLM narrative grounded strictly on the exact CSV rows of df
    if provider in ("openai", "gemini") and api_key:
        try:
            preview_csv = df.head(25).to_csv(index=False)
            sys_prompt = (
                "You are NoCap HR Copilot: sharp, direct, zero-fluff ('no cap, only faxx 💯') HR data analyst.\n"
                "STRICT GROUNDING RULE: Cite ONLY numbers and categories present in the provided SQL result table. "
                "Do not invent, extrapolate, or assume external facts. Keep the answer punchy in 2-4 concise sentences."
            )
            usr_prompt = f"Question: {question}\n\nSQL Result Table:\n{preview_csv}"
            if provider == "openai":
                return _call_openai_chat(api_key, sys_prompt, usr_prompt)
            return _call_gemini_chat(api_key, sys_prompt, usr_prompt)
        except Exception:
            pass  # Fall back gracefully to deterministic data-grounded summary

    # Deterministic data-grounded summary (No Cap, Only Faxx)
    if len(df) == 1 and "total_headcount" in df.columns:
        r = df.iloc[0]
        parts = [
            f"**No cap, only faxx 💯:** Out of **{int(r['total_headcount']):,}** matching employees, "
            f"**{int(r['total_leavers']):,}** bounced (**{r['attrition_rate_pct']}%** attrition) while "
            f"**{int(r['total_retained']):,}** stayed locked in."
        ]
        if "avg_estimated_tenure_years" in df.columns:
            parts.append(
                f"Avg tenure sits at **{r['avg_estimated_tenure_years']} yrs** and avg pay is "
                f"**SAR {float(r['avg_estimated_salary_sar']):,.0f}/mo**."
            )
        return " ".join(parts)

    if "factor_name" in df.columns and "attrition_spread_pp" in df.columns:
        top3 = df.head(3)
        highlights = [
            f"**{row['factor_name']}** ({row['attrition_spread_pp']} pp gap: "
            f"{row['highest_risk_group']} vs. {row['lowest_risk_group']})"
            for _, row in top3.iterrows()
        ]
        return (
            "**Pure faxx from SQLite receipts 💯:** Biggest turnover drivers (N ≥ 20 groups) are "
            + "; ".join(highlights)
            + "."
        )

    dim_col = df.columns[0]
    if "unpaid_ot_pct" in df.columns and "recognition_pct" in df.columns and dim_col == "department":
        best = df.sort_values("attrition_rate_pct", ascending=True).iloc[0]
        worst = df.sort_values("attrition_rate_pct", ascending=False).iloc[0]
        return (
            f"**Here's why they got aura 💯:** **{best['department']}** has the lowest turnover (**{best['attrition_rate_pct']}%**) "
            f"backed by higher satisfaction (**{best['avg_satisfaction_score']}/3**), **{best['recognition_pct']}%** recognition, "
            f"and only **{best['unpaid_ot_pct']}%** unpaid overtime. Compare that to **{worst['department']}** "
            f"(**{worst['attrition_rate_pct']}%** attrition, **{worst['avg_satisfaction_score']}/3** satisfaction, "
            f"**{worst['unpaid_ot_pct']}%** unpaid overtime)."
        )

    if "attrition_rate_pct" in df.columns and "headcount" in df.columns:
        if "tenure" in question.lower() and "avg_estimated_tenure_years" in df.columns:
            hi = df.sort_values("avg_estimated_tenure_years", ascending=False).iloc[0]
            lo = df.sort_values("avg_estimated_tenure_years", ascending=True).iloc[0]
            return (
                f"**Real talk (SQLite receipts) 💯:** **{hi[dim_col]}** holds the longest avg tenure at "
                f"**{hi['avg_estimated_tenure_years']} yrs** (n={int(hi['headcount'])}), while "
                f"**{lo[dim_col]}** has the shortest at **{lo['avg_estimated_tenure_years']} yrs** "
                f"(n={int(lo['headcount'])})."
            )

        # Highlight highest/lowest, respecting sample_status or headcount >= 20 if department
        if dim_col == "department" and (df["headcount"] >= 20).any():
            eligible = df[df["headcount"] >= 20]
            top_el = eligible.sort_values("attrition_rate_pct", ascending=False).iloc[0]
            low_el = eligible.sort_values("attrition_rate_pct", ascending=True).iloc[0]
            small_top = df[df["headcount"] < 20].sort_values("attrition_rate_pct", ascending=False)
            msg = (
                f"**No cap, only faxx 💯:** Among legit-sample depts (**N ≥ 20**), **{top_el[dim_col]}** "
                f"is taking the biggest hit at **{top_el['attrition_rate_pct']}%** ({int(top_el['leavers'])}/"
                f"{int(top_el['headcount'])} left), while **{low_el[dim_col]}** holds the line at "
                f"**{low_el['attrition_rate_pct']}%** ({int(low_el['leavers'])}/{int(low_el['headcount'])})."
            )
            if not small_top.empty:
                s0 = small_top.iloc[0]
                msg += (
                    f" Tiny teams under 20 (like **{s0[dim_col]}** at **{s0['attrition_rate_pct']}%**, "
                    f"n={int(s0['headcount'])}) get flagged **Insufficient Sample** so they don't cap the leaderboard."
                )
            return msg

        hi = df.sort_values("attrition_rate_pct", ascending=False).iloc[0]
        lo = df.sort_values("attrition_rate_pct", ascending=True).iloc[0]
        return (
            f"**Straight faxx 💯:** Across **{len(df)}** {dim_col.replace('_', ' ')} groups, "
            f"**{hi[dim_col]}** tops turnover at **{hi['attrition_rate_pct']}%** ({int(hi['leavers'])}/"
            f"{int(hi['headcount'])}), while **{lo[dim_col]}** stays lowest at "
            f"**{lo['attrition_rate_pct']}%** ({int(lo['leavers'])}/{int(lo['headcount'])})."
        )

    return f"**SQLite faxx 💯:** Returned **{len(df)}** row(s) across: {', '.join(df.columns)}."


def answer_hr_question(
    question: str,
    provider: str = "built-in",
    api_key: Optional[str] = None,
    db_path: Optional[str] = None,
    previous_question: Optional[str] = None,
) -> ChatbotResponse:
    """
    End-to-end NL-to-SQL chatbot pipeline:
    Question -> Read-only SQL -> SQLite execution -> Plotly chart -> Grounded explanation.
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
            engine_used="built-in",
            caveats=[],
            error="Empty question.",
        )

    engine_used = "semantic-sql"
    caveats: List[str] = []
    chart_type = "bar"
    sql = ""

    # 1. Try LLM SQL generation if requested and API key is supplied
    if provider in ("openai", "gemini") and api_key and api_key.strip():
        try:
            candidate_sql = generate_sql_with_llm(question, provider, api_key.strip(), db_path=db_path)
            df, executed_sql = execute_read_only_query(candidate_sql, db_path=db_path)
            sql = candidate_sql
            engine_used = provider
            chart_type = "metric" if len(df) == 1 and len(df.columns) >= 3 else (
                "horizontal_bar" if len(df) > 8 else "bar"
            )
            figure = build_plotly_figure(df, chart_type, question)
            explanation = explain_result_from_data(
                question, df, caveats, provider=provider, api_key=api_key.strip()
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
        except (UnsafeSQLError, urllib.error.URLError, Exception) as exc:
            caveats.append(
                f"LLM SQL fallback triggered ({type(exc).__name__}); executed deterministic read-only SQL instead."
            )

    # 2. Deterministic Semantic SQL Planner
    sql, chart_type, planner_caveats = plan_sql_deterministic(question, previous_question=previous_question)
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

