"""
planner.py
Deterministic Semantic NL-to-SQL planner with multi-turn follow-up context.
"""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple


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


def normalize_history(
    conversation_history: Optional[List[Dict[str, str]]],
    previous_question: Optional[str],
) -> List[Dict[str, str]]:
    """Normalize conversation history into a chronological list of turn dicts."""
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
    for col, label, keywords, order_col in DIMENSION_CATALOG:
        for kw in keywords:
            if re.search(rf"\b{re.escape(kw)}\b", q_lower):
                return (col, label, order_col)
    return None


def _build_top_factors_sql(where_sql: str) -> str:
    """Measure attrition-rate spread (max - min) across 11 survey dimensions in SQLite."""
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


def _build_department_risk_sql() -> str:
    return """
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


def _infer_context_from_history(
    history: List[Dict[str, str]],
) -> Tuple[Optional[Tuple[str, str, Optional[str]]], Dict[str, str]]:
    """Recover the latest grouping dimension and entity filters from prior turns."""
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


def _resolve_order_sql(
    dim_col: str,
    order_col: Optional[str],
    wants_tenure: bool,
    wants_salary: bool,
    wants_satisfaction: bool,
    wants_highest: bool,
    wants_lowest: bool,
    caveats: List[str],
) -> str:
    if wants_tenure:
        caveats.append("Tenure uses interval midpoints and reflects tenure at the last organization left.")
        return "avg_estimated_tenure_years ASC" if wants_lowest else "avg_estimated_tenure_years DESC"
    if wants_salary:
        caveats.append("Salary figures use standardized SAR bracket midpoints.")
        return "avg_estimated_salary_sar ASC" if wants_lowest else "avg_estimated_salary_sar DESC"
    if wants_satisfaction:
        return "avg_satisfaction_score ASC" if wants_lowest else "avg_satisfaction_score DESC"
    if wants_highest:
        if dim_col == "department":
            return "CASE WHEN COUNT(*) >= 20 THEN 0 ELSE 1 END ASC, attrition_rate_pct DESC, headcount DESC"
        return "attrition_rate_pct DESC, headcount DESC"
    if wants_lowest:
        if dim_col == "department":
            return "CASE WHEN COUNT(*) >= 20 THEN 0 ELSE 1 END ASC, attrition_rate_pct ASC, headcount DESC"
        return "attrition_rate_pct ASC, headcount DESC"
    if order_col:
        return f"{order_col} ASC"
    return "attrition_rate_pct DESC, headcount DESC"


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
    history = normalize_history(conversation_history, previous_question)
    caveats: List[str] = []

    is_followup = bool(history) and any(
        re.search(p, q_lower)
        for p in [
            r"\bwhy\b", r"\bthey\b", r"\bthem\b", r"\bthose\b", r"\bthat\b",
            r"\bhow come\b", r"\bexplain\b", r"\bwhat about\b", r"\bhow about\b",
            r"\band for\b", r"\bonly\b", r"\bbreak (?:it|that) down\b",
            r"\bfilter\b", r"\bsame\b",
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

    # 1. "Why" follow-up when context points to departments
    if (
        is_followup
        and ("why" in q_lower or "how come" in q_lower or "explain" in q_lower)
        and inherited_dim
        and inherited_dim[0] == "department"
    ):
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
    top_factor_phrases = [
        "top factor", "top driver", "associated with turnover", "associated with attrition",
        "biggest driver", "main driver", "main reason", "key factor", "what drives attrition", "what causes attrition",
    ]
    if any(kw in q_lower for kw in top_factor_phrases) or (
        re.search(r"\bwhy\b", q_lower) and _detect_dimension(q_lower) is None
    ):
        current_filters = _extract_filter_clauses_dict(q_lower, target_dim=None)
        merged_filters = {**inherited_filters, **current_filters} if is_followup else current_filters
        where_sql = ("WHERE " + " AND ".join(merged_filters.values())) if merged_filters else ""
        caveats.append("Descriptive survey associations (spread across groups with N >= 20) do not prove causation.")
        return _build_top_factors_sql(where_sql), "horizontal_bar", caveats

    # 3. Department risk classification / risk tier
    if ("risk" in q_lower and "department" in q_lower) or "insufficient sample" in q_lower:
        caveats.append("Departments with fewer than 20 respondents are classified as 'Insufficient Sample'.")
        return _build_department_risk_sql(), "horizontal_bar", caveats

    # 4. Target dimension detection + follow-up inheritance
    primary_dim = _detect_dimension(q_lower)
    if is_followup and inherited_dim is not None:
        if primary_dim is None or (
            primary_dim[0] == "gender" and re.search(r"\b(only|for|what about|how about|and for)\b", q_lower)
        ):
            primary_dim = inherited_dim

    if primary_dim is None and (slang_loss or slang_win or re.search(r"\bwho\b", q_lower)):
        primary_dim = ("department", "Department", None)

    wants_tenure = any(w in q_lower for w in ["average tenure", "avg tenure", "mean tenure", "tenure across"])
    wants_salary = any(w in q_lower for w in ["average salary", "avg salary", "mean salary", "pay across"])
    wants_satisfaction = any(w in q_lower for w in ["average satisfaction", "avg satisfaction", "satisfaction score"])
    wants_lowest = slang_win or any(w in q_lower for w in ["lowest", "least", "minimum", "best retention"])
    wants_highest = slang_loss or any(w in q_lower for w in ["highest", "most", "maximum", "worst", "top"])

    if (wants_tenure or wants_salary) and "department" in q_lower:
        primary_dim = ("department", "Department", None)

    # 5. Macro KPI summary if no grouping dimension matched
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

    having_clause, sample_expr = "", ""
    limit_n = _detect_limit(q_lower)
    if dim_col == "department":
        sample_expr = "CASE WHEN COUNT(*) < 20 THEN 'Insufficient Sample (<20)' ELSE 'Eligible (N>=20)' END AS sample_status,"
        caveats.append("Departments with N < 20 are flagged as Insufficient Sample (<20) to prevent small-sample bias.")
    elif dim_col == "job_title":
        having_clause = "HAVING COUNT(*) >= 5" if limit_n is None else ""
        caveats.append("Job role comparison focuses on roles with at least 5 survey respondents to avoid 1-person distortion.")

    order_sql = _resolve_order_sql(
        dim_col, order_col, wants_tenure, wants_salary, wants_satisfaction, wants_highest, wants_lowest, caveats
    )
    limit_sql = f"\nLIMIT {limit_n}" if limit_n else ""

    raw_sql = f"""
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
    sql = "\n".join(line for line in raw_sql.splitlines() if line.strip())

    chart_type = "horizontal_bar" if dim_col in {"department", "sector", "job_title"} else "bar"
    if dim_col == "tenure_last_org_band":
        caveats.append("Tenure for non-leavers may be ambiguous (Question 7 asks tenure at the last organization left).")
    return sql, chart_type, caveats
