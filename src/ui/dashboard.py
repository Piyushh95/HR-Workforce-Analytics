"""
dashboard.py
Dashboard header, KPI cards, interactive Plotly charts, risk matrix, and insights views.
"""

from __future__ import annotations

import html
from typing import Dict, List

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from src.analytics import (
    get_department_risk_classification,
    get_job_satisfaction_breakdown,
    get_overtime_and_compensation_breakdown,
    get_retention_sankey_data,
    get_salary_band_breakdown,
    get_sentiment_radar_data,
    get_tenure_distribution,
)
from src.insights import generate_hr_insights
from src.ui.styles import RISK_COLOR_MAP


def render_brand_header() -> None:
    st.markdown(
        """
        <div class="top-brand-bar">
            <div class="brand-left">
                <svg width="36" height="36" viewBox="0 0 36 36" fill="none" xmlns="http://www.w3.org/2000/svg">
                    <rect x="2" y="2" width="32" height="32" rx="9" fill="#E7EDE7" stroke="#4A6B5D" stroke-width="1.6"/>
                    <rect x="9" y="18" width="4" height="9" rx="1.5" fill="#4A6B5D"/>
                    <rect x="16" y="13" width="4" height="14" rx="1.5" fill="#4A6B5D"/>
                    <rect x="23" y="9" width="4" height="18" rx="1.5" fill="#C4685B"/>
                </svg>
                <div>
                    <div class="brand-title">HR Workforce <span style="color:#4A6B5D;">Intelligence</span></div>
                    <div class="brand-sub">People Analytics Hub · Empirical Retention Diagnostics</div>
                </div>
            </div>
            <div class="status-pill">
                <span class="status-dot"></span>
                Read-Only SQLite · N = 1,191
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_kpi_cards(kpis: Dict[str, float], sat_df: pd.DataFrame) -> None:
    total = max(1, kpis["total_headcount"])
    retained_pct = (kpis["total_retained"] / total) * 100.0
    sat_positive = 0
    if not sat_df.empty:
        sat_positive = int(
            sat_df[sat_df["job_satisfaction"].isin(["Satisfied", "Very satisfied"])]["headcount"].sum()
        )
    sat_positive_pct = (sat_positive / total) * 100.0

    c1, c2, c3, c4 = st.columns(4)
    with c1:
        st.markdown(
            f"""
            <div class="kpi-card kpi-sage">
                <div class="kpi-title">Retained Headcount</div>
                <div class="kpi-number">{kpis['total_retained']:,}</div>
                <div class="kpi-foot"><span class="dot-sage"></span> {retained_pct:.1f}% of {kpis['total_headcount']:,} surveyed</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with c2:
        st.markdown(
            f"""
            <div class="kpi-card kpi-blush">
                <div class="kpi-title">Attrition Rate</div>
                <div class="kpi-number">{kpis['attrition_rate_pct']:.1f}%</div>
                <div class="kpi-foot"><span class="dot-blush"></span> {kpis['total_leavers']:,} reported leavers</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with c3:
        st.markdown(
            f"""
            <div class="kpi-card kpi-ivory">
                <div class="kpi-title">Job Satisfaction</div>
                <div class="kpi-number">{kpis['avg_satisfaction_score']:.2f} <small>/ 3</small></div>
                <div class="sat-track"><div class="sat-fill" style="width: {min(100, sat_positive_pct):.1f}%;"></div></div>
                <div class="kpi-foot">{sat_positive_pct:.0f}% Satisfied or Very Satisfied</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with c4:
        st.markdown(
            f"""
            <div class="kpi-card kpi-sand">
                <div class="kpi-title">Avg Tenure & Pay</div>
                <div class="kpi-number">{kpis['estimated_avg_tenure_years']:.1f} <small>yrs</small></div>
                <div class="kpi-foot">Est. Pay: SAR {kpis['estimated_avg_salary_sar']:,.0f} / mo</div>
            </div>
            """,
            unsafe_allow_html=True,
        )


def build_alluvial_sankey(sankey_df: pd.DataFrame) -> go.Figure:
    """Build a soft Sage & Blush Sankey diagram from Tenure -> Satisfaction -> Outcome counts."""
    if sankey_df.empty:
        return go.Figure()

    tenure_nodes = ["Early (<5 yrs)", "Mid (5-10 yrs)", "Senior (11+ yrs)"]
    sat_nodes = ["Not satisfied", "Satisfied", "Very satisfied"]
    outcome_nodes = ["Retained", "Left"]

    labels = (
        [t for t in tenure_nodes if t in sankey_df["tenure_stage"].values]
        + [s for s in sat_nodes if s in sankey_df["job_satisfaction"].values]
        + [o for o in outcome_nodes if o in sankey_df["outcome"].values]
    )

    idx_map = {lbl: i for i, lbl in enumerate(labels)}
    node_colors = {
        "Early (<5 yrs)": "#D7DDD4",
        "Mid (5-10 yrs)": "#B7C9BC",
        "Senior (11+ yrs)": "#69897A",
        "Not satisfied": "#DDA79F",
        "Satisfied": "#C5D4C6",
        "Very satisfied": "#557A69",
        "Retained": "#4A6B5D",
        "Left": "#C4685B",
    }

    sources, targets, values, link_colors = [], [], [], []
    g1 = sankey_df.groupby(["tenure_stage", "job_satisfaction"], as_index=False)["employees"].sum()
    for _, r in g1.iterrows():
        sources.append(idx_map[r["tenure_stage"]])
        targets.append(idx_map[r["job_satisfaction"]])
        values.append(int(r["employees"]))
        link_colors.append(
            "rgba(196, 104, 91, 0.24)" if r["job_satisfaction"] == "Not satisfied" else "rgba(74, 107, 93, 0.20)"
        )

    g2 = sankey_df.groupby(["job_satisfaction", "outcome"], as_index=False)["employees"].sum()
    for _, r in g2.iterrows():
        sources.append(idx_map[r["job_satisfaction"]])
        targets.append(idx_map[r["outcome"]])
        values.append(int(r["employees"]))
        link_colors.append(
            "rgba(196, 104, 91, 0.34)" if r["outcome"] == "Left" else "rgba(74, 107, 93, 0.28)"
        )

    fig = go.Figure(
        go.Sankey(
            arrangement="snap",
            node=dict(
                pad=14,
                thickness=16,
                line=dict(color="#FFFFFF", width=0.8),
                label=labels,
                color=[node_colors.get(lbl, "#B9B6AE") for lbl in labels],
            ),
            link=dict(source=sources, target=targets, value=values, color=link_colors),
        )
    )
    fig.update_layout(
        height=290,
        margin=dict(l=6, r=6, t=10, b=10),
        paper_bgcolor="#FFFFFF",
        font=dict(size=11, color="#242423"),
    )
    return fig


def build_sentiment_radar(radar_df: pd.DataFrame) -> go.Figure:
    """Build a radial engagement/sentiment radar chart comparing Retained vs Left."""
    categories = ["Job Satisfaction", "Job Support", "Commitment", "Environment", "Work-Life", "Engagement"]
    cols = ["job_satisfaction", "job_support", "commitment", "environment", "work_life", "engagement"]

    fig = go.Figure()
    style_map = {
        "Retained": ("#4A6B5D", "rgba(74, 107, 93, 0.22)"),
        "Left": ("#C4685B", "rgba(196, 104, 91, 0.16)"),
    }
    for _, row in radar_df.iterrows():
        status = row["status"]
        vals = [float(row[c]) for c in cols]
        line_c, fill_c = style_map.get(status, ("#6B6A64", "rgba(107,106,100,0.15)"))
        fig.add_trace(
            go.Scatterpolar(
                r=vals + [vals[0]],
                theta=categories + [categories[0]],
                fill="toself",
                fillcolor=fill_c,
                line=dict(color=line_c, width=2.2),
                marker=dict(size=5, color=line_c),
                name=status,
            )
        )
    fig.update_layout(
        height=290,
        polar=dict(
            bgcolor="#FFFFFF",
            radialaxis=dict(visible=True, range=[0, 100], tickfont=dict(size=9, color="#7A7872"), gridcolor="#ECEAE2"),
            angularaxis=dict(tickfont=dict(size=10, color="#3A3935"), gridcolor="#ECEAE2"),
        ),
        legend=dict(orientation="h", yanchor="bottom", y=-0.18, xanchor="center", x=0.5),
        margin=dict(l=64, r=64, t=24, b=38),
        paper_bgcolor="#FFFFFF",
        font=dict(color="#242423"),
    )
    return fig


def build_tenure_area_chart(ten_df: pd.DataFrame) -> go.Figure:
    """Smooth spline area flow chart across tenure cohorts."""
    fig = go.Figure()
    if ten_df.empty:
        return fig

    for col, label, line_c, fill_c in [
        ("retained", "Retained", "#4A6B5D", "rgba(74, 107, 93, 0.16)"),
        ("leavers", "Left", "#C4685B", "rgba(196, 104, 91, 0.16)"),
    ]:
        fig.add_trace(
            go.Scatter(
                x=ten_df["tenure_last_org_band"],
                y=ten_df[col],
                mode="lines+markers",
                name=label,
                line=dict(shape="spline", color=line_c, width=2.5),
                fill="tozeroy",
                fillcolor=fill_c,
            )
        )

    fig.update_layout(
        height=225,
        margin=dict(l=12, r=12, t=8, b=10),
        plot_bgcolor="#FFFFFF",
        paper_bgcolor="#FFFFFF",
        legend=dict(orientation="h", yanchor="top", y=1.12, x=0),
        xaxis=dict(title="", showgrid=False, tickfont=dict(size=10)),
        yaxis=dict(title="Employees", gridcolor="#F0EEE6", tickfont=dict(size=10)),
        font=dict(color="#242423"),
    )
    return fig


def render_insights_section(filters: Dict[str, List[str]]) -> None:
    """Render HTML-escaped insight cards grounded in live SQLite analytics."""
    for ins in generate_hr_insights(filters=filters):
        badge_cls = {
            "high": "badge-high",
            "medium": "badge-medium",
            "positive": "badge-positive",
            "info": "badge-info",
        }.get(ins.severity, "badge-info")
        caveat_html = (
            f"<div style='font-size:0.76rem;color:#6B6A64;margin-top:0.35rem;'>"
            f"<em>Caveat: {html.escape(ins.caveat)}</em></div>"
            if ins.caveat
            else ""
        )
        st.markdown(
            f"""
            <div class="insight-card">
                <span class="badge {badge_cls}">{html.escape(ins.category)}</span>
                <div style="font-size:0.98rem;font-weight:700;color:#242423;margin-bottom:0.25rem;">
                    {html.escape(ins.title)}
                </div>
                <div style="font-size:0.86rem;color:#3A3935;line-height:1.45;">
                    {html.escape(ins.summary)}
                </div>
                <div style="font-size:0.82rem;color:#4A6B5D;margin-top:0.4rem;font-weight:600;">
                    Recommended Action: {html.escape(ins.recommendation)}
                </div>
                {caveat_html}
            </div>
            """,
            unsafe_allow_html=True,
        )


def render_dashboard_view(active_filters: Dict[str, List[str]], show_insights_inline: bool) -> None:
    sankey_df = get_retention_sankey_data(filters=active_filters)
    radar_df = get_sentiment_radar_data(filters=active_filters)
    ten_df = get_tenure_distribution(filters=active_filters)

    m_left, m_right = st.columns(2, gap="medium")
    with m_left:
        with st.container(border=True):
            st.markdown('<div class="panel-heading">Alluvial Retention & Career Journey Map</div>', unsafe_allow_html=True)
            st.markdown('<div class="panel-caption">Tenure Stage → Job Satisfaction → Retention Outcome</div>', unsafe_allow_html=True)
            st.plotly_chart(build_alluvial_sankey(sankey_df), width="stretch")

    with m_right:
        with st.container(border=True):
            st.markdown('<div class="panel-heading">Radial Engagement & Sentiment Dynamics</div>', unsafe_allow_html=True)
            st.markdown('<div class="panel-caption">Normalized 0–100 index across 6 survey dimensions</div>', unsafe_allow_html=True)
            st.plotly_chart(build_sentiment_radar(radar_df), width="stretch")

    b_left, b_right = st.columns([1.3, 1.0], gap="medium")
    with b_left:
        with st.container(border=True):
            st.markdown('<div class="panel-heading">Tenure Cohort & Retention Flow</div>', unsafe_allow_html=True)
            st.plotly_chart(build_tenure_area_chart(ten_df), width="stretch")
            st.caption("Survey Q7 measures tenure at the last organization left; non-leaver tenure has survey ambiguity.")

    with b_right:
        with st.container(border=True):
            st.markdown('<div class="panel-heading">Deep-Dive Shortcuts</div>', unsafe_allow_html=True)
            st.markdown('<div class="panel-caption">Explore detailed breakdowns & statistical risk tiers</div>', unsafe_allow_html=True)
            for label, target in [
                ("Open Department Risk Matrix (N ≥ 20)", "Risk Matrix"),
                ("Open Retention & Overtime Flow", "Retention Flow"),
                ("Open Sentiment & Satisfaction Hub", "Sentiment Hub"),
                ("Open Automated AI Insights", "AI Insights"),
            ]:
                if st.button(label, width="stretch"):
                    st.session_state.nav_view = target
                    st.rerun()

    if show_insights_inline:
        st.markdown("#### Automated AI Workforce Insights")
        render_insights_section(active_filters)


def render_retention_flow_view(active_filters: Dict[str, List[str]], kpis: Dict[str, float]) -> None:
    dept_df = get_department_risk_classification(filters=active_filters)
    ot_df = get_overtime_and_compensation_breakdown(filters=active_filters)
    sal_df = get_salary_band_breakdown(filters=active_filters)

    with st.container(border=True):
        st.markdown('<div class="panel-heading">Department Attrition Rate vs. Company Benchmark</div>', unsafe_allow_html=True)
        fig_dept = px.bar(
            dept_df.sort_values("attrition_rate_pct", ascending=True),
            x="attrition_rate_pct",
            y="department",
            orientation="h",
            color="risk_classification",
            color_discrete_map=RISK_COLOR_MAP,
            text="attrition_rate_pct",
            hover_data=["total_headcount", "leavers_count"],
        )
        fig_dept.add_vline(x=kpis["attrition_rate_pct"], line_dash="dash", line_color="#242423")
        fig_dept.update_traces(texttemplate="%{text:.1f}%", textposition="outside")
        fig_dept.update_layout(height=470, plot_bgcolor="#FFFFFF", paper_bgcolor="#FFFFFF", xaxis_title="Attrition %", yaxis_title="")
        st.plotly_chart(fig_dept, width="stretch")

    c_ot, c_sal = st.columns(2, gap="medium")
    with c_ot:
        with st.container(border=True):
            st.markdown('<div class="panel-heading">Overtime Compensation Parity</div>', unsafe_allow_html=True)
            fig_ot = px.bar(
                ot_df,
                x="payment_overtime",
                y="attrition_rate_pct",
                color="payment_overtime",
                color_discrete_sequence=["#C4685B", "#7A8E83", "#4A6B5D"],
                text="attrition_rate_pct",
            )
            fig_ot.update_traces(texttemplate="%{text:.1f}%", textposition="outside")
            fig_ot.update_layout(height=280, showlegend=False, plot_bgcolor="#FFFFFF", paper_bgcolor="#FFFFFF", xaxis_title="", yaxis_title="Attrition %")
            st.plotly_chart(fig_ot, width="stretch")
    with c_sal:
        with st.container(border=True):
            st.markdown('<div class="panel-heading">Monthly Salary Band Volume & Attrition</div>', unsafe_allow_html=True)
            fig_sal = px.bar(
                sal_df,
                x="monthly_salary_band",
                y="headcount",
                color="attrition_rate_pct",
                color_continuous_scale=["#4A6B5D", "#D4A359", "#C4685B"],
                text="attrition_rate_pct",
            )
            fig_sal.update_traces(texttemplate="%{text:.1f}%", textposition="outside")
            fig_sal.update_layout(height=280, plot_bgcolor="#FFFFFF", paper_bgcolor="#FFFFFF", xaxis_title="", yaxis_title="Headcount")
            st.plotly_chart(fig_sal, width="stretch")


def render_sentiment_hub_view(active_filters: Dict[str, List[str]], sat_df: pd.DataFrame) -> None:
    radar_df = get_sentiment_radar_data(filters=active_filters)
    c_s1, c_s2 = st.columns(2, gap="medium")
    with c_s1:
        with st.container(border=True):
            st.markdown('<div class="panel-heading">Job Satisfaction Turnover Gradient</div>', unsafe_allow_html=True)
            fig_sat = px.bar(
                sat_df,
                x="job_satisfaction",
                y="attrition_rate_pct",
                color="job_satisfaction",
                color_discrete_map={
                    "Not satisfied": "#C4685B",
                    "Satisfied": "#D4A359",
                    "Very satisfied": "#4A6B5D",
                },
                text="attrition_rate_pct",
                hover_data=["headcount", "leavers"],
            )
            fig_sat.update_traces(texttemplate="%{text:.1f}%", textposition="outside")
            fig_sat.update_layout(height=300, showlegend=False, plot_bgcolor="#FFFFFF", paper_bgcolor="#FFFFFF", xaxis_title="", yaxis_title="Attrition %")
            st.plotly_chart(fig_sat, width="stretch")
    with c_s2:
        with st.container(border=True):
            st.markdown('<div class="panel-heading">6-Dimension Workplace Sentiment Radar</div>', unsafe_allow_html=True)
            st.plotly_chart(build_sentiment_radar(radar_df), width="stretch")


def render_risk_matrix_view(active_filters: Dict[str, List[str]], kpis: Dict[str, float]) -> None:
    dept_df = get_department_risk_classification(filters=active_filters)
    with st.container(border=True):
        st.markdown('<div class="panel-heading">Department Risk Classification (HAVING COUNT(*) ≥ 20)</div>', unsafe_allow_html=True)
        st.markdown(
            '<div class="panel-caption">Units with fewer than 20 respondents are flagged (small_sample = 1) as Insufficient Sample</div>',
            unsafe_allow_html=True,
        )
        fig_risk = px.scatter(
            dept_df,
            x="total_headcount",
            y="attrition_rate_pct",
            size="total_headcount",
            color="risk_classification",
            hover_name="department",
            color_discrete_map=RISK_COLOR_MAP,
            labels={"total_headcount": "Department Sample Size (N)", "attrition_rate_pct": "Attrition Rate (%)"},
        )
        fig_risk.add_vline(x=20, line_dash="dash", line_color="#4A6B5D", annotation_text="N = 20 Threshold")
        fig_risk.add_hline(y=kpis["attrition_rate_pct"], line_dash="dot", line_color="#242423")
        fig_risk.update_layout(height=350, plot_bgcolor="#FFFFFF", paper_bgcolor="#FFFFFF")
        st.plotly_chart(fig_risk, width="stretch")
        st.dataframe(dept_df, width="stretch", hide_index=True)
