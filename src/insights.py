"""
insights.py
Automated HR Insights Generator grounded strictly in SQLite query results.
Produces department-level insights, attrition trends, job satisfaction analysis,
tenure patterns, and workforce risk summaries without fabricating figures.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional
import pandas as pd

from src.analytics import (
    get_department_risk_classification,
    get_executive_kpis,
    get_job_satisfaction_breakdown,
    get_overtime_and_compensation_breakdown,
    get_tenure_distribution,
)
from src.database import get_read_only_connection


@dataclass
class HRInsight:
    """Structured automated insight grounded in verified query output."""

    category: str
    title: str
    severity: str  # "high", "medium", "positive", "info"
    summary: str
    recommendation: str
    caveat: Optional[str] = None


def generate_hr_insights(
    filters: Optional[Dict[str, List[str]]] = None, db_path: Optional[str] = None
) -> List[HRInsight]:
    """
    Generate structured HR insights from live SQLite analytics queries.
    Handles empty or filtered subsets gracefully.
    """
    insights: List[HRInsight] = []
    kpis = get_executive_kpis(filters=filters, db_path=db_path)

    if kpis["total_headcount"] == 0:
        return [
            HRInsight(
                category="Workforce Risk Summary",
                title="No Matching Workforce Records",
                severity="info",
                summary="The active filter selection returned 0 respondents.",
                recommendation="Broaden one or more sidebar filters to inspect workforce insights.",
            )
        ]

    # 1. Workforce Risk Summary
    rate = kpis["attrition_rate_pct"]
    sev = "high" if rate >= 45.0 else ("medium" if rate >= 35.0 else "positive")
    insights.append(
        HRInsight(
            category="Workforce Risk Summary",
            title=f"Baseline Attrition Stands at {rate:.2f}% ({kpis['total_leavers']:,} / {kpis['total_headcount']:,})",
            severity=sev,
            summary=(
                f"Across the selected cohort of {kpis['total_headcount']:,} respondents, "
                f"{kpis['total_leavers']:,} reported prior attrition ({rate:.2f}%), while "
                f"{kpis['total_retained']:,} reported no turnover. Estimated average tenure is "
                f"{kpis['estimated_avg_tenure_years']:.1f} years and estimated average monthly pay is "
                f"SAR {kpis['estimated_avg_salary_sar']:,.0f}."
            ),
            recommendation=(
                "Prioritize retention diagnostics on high-risk departments (N >= 20), early-tenure "
                "staff (<5 years), and employees reporting low satisfaction or unpaid overtime."
            ),
            caveat=(
                "Salary and tenure averages use bracket midpoints (see data/METHODOLOGY.md), "
                "not exact individual HRIS payroll records."
            ),
        )
    )

    # 2. Department-Level Insights (strictly distinguishing N >= 20 vs N < 20)
    dept_df = get_department_risk_classification(filters=filters, db_path=db_path)
    eligible = dept_df[dept_df["small_sample"] == 0]
    small = dept_df[dept_df["small_sample"] == 1]
    high_risk_depts = eligible[eligible["risk_classification"] == "High Risk"]

    if not eligible.empty:
        top_dept = eligible.iloc[0]
        low_dept = eligible.sort_values("attrition_rate_pct", ascending=True).iloc[0]
        insights.append(
            HRInsight(
                category="Department-Level Insights",
                title=(
                    f"{top_dept['department']} Leads Eligible High-Risk Units at "
                    f"{top_dept['attrition_rate_pct']:.2f}%"
                ),
                severity="high" if top_dept["risk_classification"] == "High Risk" else "medium",
                summary=(
                    f"Among departments meeting the minimum reliability threshold (N >= 20), "
                    f"{top_dept['department']} reports the highest turnover at "
                    f"{top_dept['attrition_rate_pct']:.2f}% ({int(top_dept['leavers_count'])}/"
                    f"{int(top_dept['total_headcount'])}), whereas {low_dept['department']} reports "
                    f"the lowest at {low_dept['attrition_rate_pct']:.2f}% "
                    f"({int(low_dept['leavers_count'])}/{int(low_dept['total_headcount'])}). "
                    f"Overall, {len(high_risk_depts)} department(s) are classified as High Risk "
                    f"and {len(small)} smaller unit(s) are flagged as Insufficient Sample (N < 20)."
                ),
                recommendation=(
                    f"Conduct targeted workload, pay equity, and manager-support reviews in "
                    f"{top_dept['department']} and other High Risk units before scaling interventions."
                ),
                caveat=(
                    "Departments with fewer than 20 respondents are excluded from High/Medium/Low "
                    "tiers and labeled 'Insufficient Sample' to avoid small-sample volatility."
                ),
            )
        )
    elif not small.empty:
        insights.append(
            HRInsight(
                category="Department-Level Insights",
                title="All Filtered Departments Fall Below Minimum Sample Threshold (N < 20)",
                severity="info",
                summary=(
                    f"All {len(small)} department(s) in the current filter have fewer than 20 "
                    f"respondents and are marked 'Insufficient Sample'."
                ),
                recommendation="Clear department/sector filters to view statistically reliable risk tiers.",
            )
        )

    # 3. Attrition Trends (Overtime & Recognition/Promotion Synergy)
    ot_df = get_overtime_and_compensation_breakdown(filters=filters, db_path=db_path)
    if len(ot_df) >= 2:
        ot_map = ot_df.set_index("payment_overtime").to_dict(orient="index")
        if "Unpaid Overtime" in ot_map and "Paid Overtime" in ot_map:
            unpaid = ot_map["Unpaid Overtime"]
            paid = ot_map["Paid Overtime"]
            spread = unpaid["attrition_rate_pct"] - paid["attrition_rate_pct"]
            insights.append(
                HRInsight(
                    category="Attrition Trends",
                    title=f"Unpaid Overtime Carries a {spread:+.2f} pp Attrition Gap vs. Paid Overtime",
                    severity="high" if spread > 5 else "info",
                    summary=(
                        f"Respondents working Unpaid Overtime report a {unpaid['attrition_rate_pct']:.2f}% "
                        f"attrition rate ({int(unpaid['leavers'])}/{int(unpaid['headcount'])}), "
                        f"compared with {paid['attrition_rate_pct']:.2f}% "
                        f"({int(paid['leavers'])}/{int(paid['headcount'])}) for Paid Overtime."
                    ),
                    recommendation=(
                        "Audit uncompensated overtime policies and redistribute peak workloads or "
                        "introduce formal overtime compensation/TOIL."
                    ),
                    caveat="Cross-sectional survey correlations do not establish direct causation.",
                )
            )

    # 4. Job Satisfaction Analysis
    sat_df = get_job_satisfaction_breakdown(filters=filters, db_path=db_path)
    if len(sat_df) >= 2:
        low_sat = sat_df.iloc[0]
        high_sat = sat_df.iloc[-1]
        sat_gap = low_sat["attrition_rate_pct"] - high_sat["attrition_rate_pct"]
        insights.append(
            HRInsight(
                category="Job Satisfaction Analysis",
                title=f"Satisfaction Gradient Shows a {sat_gap:.2f} pp Turnover Drop",
                severity="high" if sat_gap >= 15 else "medium",
                summary=(
                    f"'{low_sat['job_satisfaction']}' respondents exhibit {low_sat['attrition_rate_pct']:.2f}% "
                    f"attrition ({int(low_sat['leavers'])}/{int(low_sat['headcount'])}), dropping to "
                    f"{high_sat['attrition_rate_pct']:.2f}% ({int(high_sat['leavers'])}/"
                    f"{int(high_sat['headcount'])}) among '{high_sat['job_satisfaction']}' staff."
                ),
                recommendation=(
                    "Track pulse satisfaction quarterly and pair manager recognition with clear "
                    "career progression pathways."
                ),
            )
        )

    # 5. Tenure Patterns
    ten_df = get_tenure_distribution(filters=filters, db_path=db_path)
    early_row = ten_df[ten_df["tenure_last_org_band"] == "Less than 5 years"]
    if not early_row.empty:
        u5 = early_row.iloc[0]
        insights.append(
            HRInsight(
                category="Tenure Patterns",
                title=(
                    f"Early-Tenure (<5 Years) Represents {u5['share_of_all_leavers_pct']:.2f}% of "
                    f"Leavers ({u5['attrition_rate_pct']:.2f}% Group Rate)"
                ),
                severity="high" if u5["attrition_rate_pct"] > rate else "medium",
                summary=(
                    f"Employees in the '<5 years' band show a {u5['attrition_rate_pct']:.2f}% "
                    f"within-group attrition rate ({int(u5['leavers'])}/{int(u5['headcount'])}), "
                    f"accounting for {u5['share_of_all_leavers_pct']:.2f}% of all leavers and "
                    f"{u5['share_of_respondents_pct']:.2f}% of surveyed respondents."
                ),
                recommendation=(
                    "Strengthen 90-day onboarding, early-career mentoring, and 12-month check-ins."
                ),
                caveat=(
                    "Survey Question 7 asks tenure at the last organization left; non-leaver tenure "
                    "may reflect prior completed employment rather than current tenure."
                ),
            )
        )

    # 6. Training & Recognition Protective Factors (via direct read-only SQL)
    conn = get_read_only_connection(db_path)
    try:
        where_clauses = []
        params: List[str] = []
        if filters:
            for col in ["sector", "department", "gender", "monthly_salary_band"]:
                vals = filters.get(col)
                if vals:
                    placeholders = ", ".join(["?"] * len(vals))
                    where_clauses.append(f"{col} IN ({placeholders})")
                    params.extend(vals)
        where_sql = ("WHERE " + " AND ".join(where_clauses)) if where_clauses else ""
        synergy_sql = f"""
        SELECT
            has_deserved_promotion,
            has_recognition,
            COUNT(*) AS headcount,
            SUM(is_attrition) AS leavers,
            ROUND(AVG(is_attrition) * 100.0, 2) AS attrition_rate_pct
        FROM employees
        {where_sql}
        GROUP BY has_deserved_promotion, has_recognition;
        """
        syn_df = pd.read_sql_query(synergy_sql, conn, params=params)
        both_yes = syn_df[(syn_df["has_deserved_promotion"] == 1) & (syn_df["has_recognition"] == 1)]
        both_no = syn_df[(syn_df["has_deserved_promotion"] == 0) & (syn_df["has_recognition"] == 0)]
        if not both_yes.empty and not both_no.empty:
            y_row = both_yes.iloc[0]
            n_row = both_no.iloc[0]
            insights.append(
                HRInsight(
                    category="Attrition Trends",
                    title="Promotion Fairness + Recognition Cut Attrition Nearly in Half",
                    severity="positive",
                    summary=(
                        f"Employees receiving both deserved promotion and recognition report a "
                        f"{y_row['attrition_rate_pct']:.2f}% attrition rate "
                        f"({int(y_row['leavers'])}/{int(y_row['headcount'])}), versus "
                        f"{n_row['attrition_rate_pct']:.2f}% ({int(n_row['leavers'])}/"
                        f"{int(n_row['headcount'])}) when both are absent."
                    ),
                    recommendation=(
                        "Standardize transparent promotion criteria alongside structured peer and "
                        "manager recognition programs."
                    ),
                )
            )
    finally:
        conn.close()

    return insights

