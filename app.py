"""
app.py
HR Workforce Intelligence — People Analytics Hub & AI Copilot
Editorial Warm-Sage & Alabaster UI powered by Read-Only SQLite + Plotly + NL-to-SQL.

Run locally:
    python -m streamlit run app.py
"""

from __future__ import annotations

from typing import Dict, List

import streamlit as st

from src.analytics import (
    get_executive_kpis,
    get_filter_options,
    get_job_satisfaction_breakdown,
)
from src.ui.copilot import render_copilot_drawer, render_copilot_settings
from src.ui.dashboard import (
    render_brand_header,
    render_dashboard_view,
    render_insights_section,
    render_kpi_cards,
    render_retention_flow_view,
    render_risk_matrix_view,
    render_sentiment_hub_view,
)
from src.ui.styles import inject_styles


st.set_page_config(
    page_title="HR Workforce Intelligence | People Analytics Hub",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="expanded",
)

inject_styles()


def main() -> None:
    filter_options = get_filter_options()
    if "nav_view" not in st.session_state:
        st.session_state.nav_view = "Dashboard"

    with st.sidebar:
        st.markdown("### HR Workforce Hub")
        st.markdown("### Navigation")
        nav_options = [
            "Dashboard",
            "Retention Flow",
            "Sentiment Hub",
            "Risk Matrix",
            "AI Insights",
        ]
        st.session_state.nav_view = st.radio(
            "Workspace View",
            options=nav_options,
            index=nav_options.index(st.session_state.nav_view),
            label_visibility="collapsed",
        )
        st.divider()
        provider, api_key = render_copilot_settings()

    render_brand_header()

    f1, f2, f3, f4, f5 = st.columns([1.2, 1.3, 0.9, 1.2, 1.0])
    with f1:
        sel_sectors = st.multiselect(
            "Sector", options=filter_options["sector"], placeholder="All Sectors", label_visibility="collapsed"
        )
    with f2:
        sel_depts = st.multiselect(
            "Department", options=filter_options["department"], placeholder="All Departments", label_visibility="collapsed"
        )
    with f3:
        sel_genders = st.multiselect(
            "Gender", options=filter_options["gender"], placeholder="All Genders", label_visibility="collapsed"
        )
    with f4:
        sel_salaries = st.multiselect(
            "Salary Band",
            options=filter_options["monthly_salary_band"],
            placeholder="All Salary Bands",
            label_visibility="collapsed",
        )
    with f5:
        show_insights_inline = st.toggle("Show AI Insights", value=False)

    active_filters: Dict[str, List[str]] = {
        "sector": sel_sectors,
        "department": sel_depts,
        "gender": sel_genders,
        "monthly_salary_band": sel_salaries,
    }
    kpis = get_executive_kpis(filters=active_filters)

    col_canvas, col_copilot = st.columns([1.95, 1.05], gap="medium")
    with col_canvas:
        sat_df = get_job_satisfaction_breakdown(filters=active_filters)
        render_kpi_cards(kpis, sat_df)
        st.markdown("<div style='height:0.75rem;'></div>", unsafe_allow_html=True)

        view = st.session_state.nav_view
        if view == "Dashboard":
            render_dashboard_view(active_filters, show_insights_inline)
        elif view == "Retention Flow":
            render_retention_flow_view(active_filters, kpis)
        elif view == "Sentiment Hub":
            render_sentiment_hub_view(active_filters, sat_df)
        elif view == "Risk Matrix":
            render_risk_matrix_view(active_filters, kpis)
        elif view == "AI Insights":
            render_insights_section(active_filters)

    with col_copilot:
        render_copilot_drawer(provider=provider, api_key=api_key)


if __name__ == "__main__":
    main()
