"""
app.py
HR Workforce Intelligence — People Analytics Hub & AI Copilot
Editorial Warm-Sage & Alabaster UI powered by Read-Only SQLite + Plotly + NL-to-SQL.

Run locally:
    python -m streamlit run app.py
"""

from __future__ import annotations

import html
import os
import re
from typing import Dict, List

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from src.analytics import (
    get_department_risk_classification,
    get_executive_kpis,
    get_filter_options,
    get_job_satisfaction_breakdown,
    get_overtime_and_compensation_breakdown,
    get_retention_sankey_data,
    get_salary_band_breakdown,
    get_sentiment_radar_data,
    get_tenure_distribution,
)
from src.insights import generate_hr_insights
from src.nl2sql import answer_hr_question


st.set_page_config(
    page_title="NoCap HR | People Analytics Hub",
    page_icon="assets/nocap_hr_logo.jpg" if os.path.exists("assets/nocap_hr_logo.jpg") else "🧢",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ----------------------------------------------------------------------
# EDITORIAL WARM-SAGE & ALABASTER CSS THEME
# ----------------------------------------------------------------------
st.markdown(
    """
    <style>
        /* Canvas & Chrome */
        .stApp, [data-testid="stAppViewContainer"] {
            background-color: #F8F7F3;
            color: #242423;
        }
        header[data-testid="stHeader"] {
            background-color: transparent;
        }
        .block-container {
            padding-top: 3.1rem;
            padding-bottom: 1.5rem;
            padding-left: 1.75rem;
            padding-right: 1.75rem;
            max-width: 100%;
        }

        /* Compact Editorial Sidebar Rail */
        section[data-testid="stSidebar"] {
            background-color: #FFFFFF;
            border-right: 1px solid #E8E5DC;
            width: 230px !important;
        }
        section[data-testid="stSidebar"] * {
            color: #242423;
        }
        section[data-testid="stSidebar"] [role="radiogroup"] label {
            padding: 0.45rem 0.65rem;
            border-radius: 8px;
            margin-bottom: 0.15rem;
            font-weight: 500;
            transition: background 0.15s ease;
        }
        section[data-testid="stSidebar"] [role="radiogroup"] label:hover {
            background-color: #F3F2EC;
        }

        /* Multiselect Pill Tags -> Sage Green */
        span[data-baseweb="tag"] {
            background-color: #E7EDE7 !important;
            color: #2F4B3F !important;
            border: 1px solid #C9D7C9 !important;
            border-radius: 999px !important;
        }
        span[data-baseweb="tag"] svg {
            fill: #2F4B3F !important;
        }

        /* Top Brand Header */
        .top-brand-bar {
            display: flex;
            align-items: center;
            justify-content: space-between;
            padding: 0.35rem 0 0.85rem 0;
            border-bottom: 1px solid #E8E5DC;
            margin-bottom: 0.9rem;
        }
        .brand-left {
            display: flex;
            align-items: center;
            gap: 0.75rem;
        }
        .brand-title {
            font-size: 1.15rem;
            font-weight: 700;
            letter-spacing: 0.04em;
            color: #242423;
            line-height: 1.1;
        }
        .brand-sub {
            font-size: 0.72rem;
            letter-spacing: 0.12em;
            color: #6B6A64;
            text-transform: uppercase;
            margin-top: 2px;
        }
        .status-pill {
            display: inline-flex;
            align-items: center;
            gap: 0.4rem;
            background: #FFFFFF;
            border: 1px solid #E2DFD5;
            border-radius: 999px;
            padding: 0.28rem 0.75rem;
            font-size: 0.76rem;
            color: #53524C;
            font-weight: 500;
        }
        .status-dot {
            width: 7px;
            height: 7px;
            border-radius: 50%;
            background: #4A6B5D;
            display: inline-block;
        }

        /* Soft-Tinted KPI Cards */
        .kpi-card {
            border-radius: 12px;
            padding: 0.95rem 1.05rem;
            border: 1px solid #E4E1D8;
            min-height: 112px;
            display: flex;
            flex-direction: column;
            justify-content: space-between;
        }
        .kpi-sage  { background-color: #E7EDE7; border-color: #CFDCD0; }
        .kpi-blush { background-color: #F7DFDA; border-color: #EAC5BE; }
        .kpi-ivory { background-color: #FFFFFF; border-color: #E4E1D8; }
        .kpi-sand  { background-color: #ECEEE6; border-color: #D9DDD0; }

        .kpi-title {
            font-size: 0.80rem;
            font-weight: 600;
            color: #3A3935;
        }
        .kpi-number {
            font-size: 1.85rem;
            font-weight: 700;
            color: #1F1F1D;
            line-height: 1.15;
            margin: 0.2rem 0;
        }
        .kpi-number small {
            font-size: 0.95rem;
            font-weight: 500;
            color: #6B6A64;
        }
        .kpi-foot {
            font-size: 0.75rem;
            color: #5B5A54;
            display: flex;
            align-items: center;
            gap: 0.35rem;
        }
        .dot-sage  { width: 7px; height: 7px; border-radius: 50%; background: #4A6B5D; display: inline-block; }
        .dot-blush { width: 7px; height: 7px; border-radius: 50%; background: #C4685B; display: inline-block; }

        .sat-track {
            width: 100%;
            height: 7px;
            background: #EAE8E1;
            border-radius: 999px;
            overflow: hidden;
            margin: 0.25rem 0 0.3rem 0;
        }
        .sat-fill {
            height: 100%;
            background: #557A69;
            border-radius: 999px;
        }

        /* Chart & Panel Surfaces */
        [data-testid="stVerticalBlockBorderWrapper"] {
            background-color: #FFFFFF !important;
            border: 1px solid #E5E2D9 !important;
            border-radius: 14px !important;
            box-shadow: 0 1px 4px rgba(36, 36, 35, 0.03);
        }
        .panel-heading {
            font-size: 0.98rem;
            font-weight: 700;
            color: #242423;
            margin-bottom: 0.15rem;
        }
        .panel-caption {
            font-size: 0.78rem;
            color: #6B6A64;
            margin-bottom: 0.45rem;
        }

        /* Copilot Chat Bubbles */
        .copilot-header {
            display: flex;
            align-items: center;
            gap: 0.65rem;
            padding-bottom: 0.6rem;
            border-bottom: 1px solid #ECE9E0;
            margin-bottom: 0.75rem;
        }
        .copilot-icon {
            width: 34px;
            height: 34px;
            border-radius: 9px;
            background: #E7EDE7;
            border: 1px solid #CFDCD0;
            display: flex;
            align-items: center;
            justify-content: center;
            font-size: 1rem;
        }
        .chat-bot-bubble {
            background-color: #F4F2EC;
            border: 1px solid #E7E4DA;
            color: #242423;
            border-radius: 12px;
            padding: 0.75rem 0.9rem;
            font-size: 0.86rem;
            line-height: 1.48;
            margin-bottom: 0.55rem;
        }
        .chat-user-bubble {
            background-color: #F7DFDA;
            border: 1px solid #EAC5BE;
            color: #242423;
            border-radius: 12px;
            padding: 0.65rem 0.9rem;
            font-size: 0.86rem;
            line-height: 1.4;
            margin-left: 1.5rem;
            margin-bottom: 0.55rem;
            font-weight: 500;
        }

        /* Buttons & Quick Chips */
        div.stButton > button {
            background-color: #FFFFFF !important;
            color: #242423 !important;
            border: 1px solid #DEDAD0 !important;
            border-radius: 999px !important;
            font-size: 0.78rem !important;
            font-weight: 500 !important;
            padding: 0.35rem 0.75rem !important;
            transition: all 0.15s ease;
        }
        div.stButton > button:hover {
            background-color: #E7EDE7 !important;
            border-color: #4A6B5D !important;
            color: #2F4B3F !important;
        }
        div[data-testid="stFormSubmitButton"] > button {
            background-color: #4A6B5D !important;
            color: #FFFFFF !important;
            border: none !important;
            border-radius: 8px !important;
            font-weight: 600 !important;
        }
        div[data-testid="stFormSubmitButton"] > button:hover {
            background-color: #3B574B !important;
        }

        /* Inputs & Selects */
        [data-baseweb="select"] > div,
        [data-testid="stTextInput"] input {
            background-color: #FFFFFF !important;
            border-color: #DFDCD2 !important;
            color: #242423 !important;
            border-radius: 8px !important;
        }
        [data-testid="InputInstructions"] {
            display: none !important;
        }

        /* Insights Cards */
        .insight-card {
            background: #FFFFFF;
            border: 1px solid #E5E2D9;
            border-radius: 12px;
            padding: 0.95rem 1.1rem;
            margin-bottom: 0.65rem;
        }
        .badge {
            display: inline-block;
            padding: 0.15rem 0.55rem;
            border-radius: 999px;
            font-size: 0.72rem;
            font-weight: 600;
            margin-bottom: 0.35rem;
        }
        .badge-high { background: #F7DFDA; color: #9C4236; }
        .badge-medium { background: #FBF1D9; color: #8A6110; }
        .badge-positive { background: #E7EDE7; color: #365748; }
        .badge-info { background: #F1EFE8; color: #52504A; }
    </style>
    """,
    unsafe_allow_html=True,
)


def _get_secret(key: str) -> str:
    """Read API key from Streamlit Cloud secrets first, then environment variables."""
    try:
        if key in st.secrets:
            return str(st.secrets[key])
    except Exception:
        pass
    return os.environ.get(key, "")


def format_bubble_html(text: str) -> str:
    """Safely escape text and convert Markdown **bold** and `code` into clean HTML."""
    safe = html.escape(text)
    safe = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", safe)
    safe = re.sub(r"`(.+?)`", r"<code>\1</code>", safe)
    return safe


def render_brand_header() -> None:
    st.markdown(
        """
        <div class="top-brand-bar">
            <div class="brand-left">
                <svg width="44" height="38" viewBox="0 0 64 54" fill="none" xmlns="http://www.w3.org/2000/svg">
                    <path d="M40 12 L46 6 L49 9 L56 3 M56 3 L51 3 M56 3 L56 8" stroke="#242423" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
                    <path d="M12 31 C12 16, 23 10, 34 10 C45 10, 50 18, 50 28 L12 31 Z" fill="#FFFFFF" stroke="#242423" stroke-width="2.2" stroke-linejoin="round"/>
                    <ellipse cx="33" cy="9.5" rx="3" ry="1.8" fill="#FFFFFF" stroke="#242423" stroke-width="1.8"/>
                    <path d="M33 10 C29 18, 28 24, 28 29" stroke="#242423" stroke-width="1.4" stroke-linecap="round" opacity="0.5"/>
                    <path d="M26 29 C38 26, 53 28, 59 33 C55 37, 41 37, 24 35 C18 34, 14 32, 12 31" fill="#FFFFFF" stroke="#242423" stroke-width="2.2" stroke-linejoin="round"/>
                    <path d="M34 36 C36 42, 47 42, 49 36" fill="#FFFFFF" stroke="#242423" stroke-width="2" stroke-linecap="round"/>
                    <circle cx="39" cy="36.5" r="1.2" fill="#242423"/>
                    <circle cx="44" cy="36.5" r="1.2" fill="#242423"/>
                    <path d="M32 16 L41 23 M41 16 L32 23" stroke="#E86855" stroke-width="2.4" stroke-linecap="round"/>
                    <circle cx="17.5" cy="25.5" r="1.4" fill="#242423"/>
                    <circle cx="22.5" cy="25.5" r="1.4" fill="#242423"/>
                </svg>
                <div>
                    <div class="brand-title">NoCap <span style="color:#E86855;">HR</span></div>
                    <div class="brand-sub">zero cap · real workforce intel 💯</div>
                </div>
            </div>
            <div class="status-pill">
                <span class="status-dot"></span>
                People Analytics Hub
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
    """Build a soft Sage & Blush Sankey diagram from real Tenure -> Satisfaction -> Outcome counts."""
    if sankey_df.empty:
        return go.Figure()

    tenure_nodes = ["Early (<5 yrs)", "Mid (5-10 yrs)", "Senior (11+ yrs)"]
    sat_nodes = ["Not satisfied", "Satisfied", "Very satisfied"]
    outcome_nodes = ["Retained", "Left"]

    labels = [t for t in tenure_nodes if t in sankey_df["tenure_stage"].values] + [
        s for s in sat_nodes if s in sankey_df["job_satisfaction"].values
    ] + [o for o in outcome_nodes if o in sankey_df["outcome"].values]

    idx_map = {lbl: i for i, lbl in enumerate(labels)}
    node_colors_lookup = {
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

    # Stage 1 -> Stage 2
    g1 = sankey_df.groupby(["tenure_stage", "job_satisfaction"], as_index=False)["employees"].sum()
    for _, r in g1.iterrows():
        sources.append(idx_map[r["tenure_stage"]])
        targets.append(idx_map[r["job_satisfaction"]])
        values.append(int(r["employees"]))
        link_colors.append(
            "rgba(196, 104, 91, 0.24)" if r["job_satisfaction"] == "Not satisfied" else "rgba(74, 107, 93, 0.20)"
        )

    # Stage 2 -> Stage 3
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
                color=[node_colors_lookup.get(lbl, "#B9B6AE") for lbl in labels],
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
    categories = [
        "Job Satisfaction",
        "Job Support",
        "Commitment",
        "Environment",
        "Work-Life",
        "Engagement",
    ]
    cols = [
        "job_satisfaction",
        "job_support",
        "commitment",
        "environment",
        "work_life",
        "engagement",
    ]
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

    fig.add_trace(
        go.Scatter(
            x=ten_df["tenure_last_org_band"],
            y=ten_df["retained"],
            mode="lines+markers",
            name="Retained",
            line=dict(shape="spline", color="#4A6B5D", width=2.5),
            fill="tozeroy",
            fillcolor="rgba(74, 107, 93, 0.16)",
        )
    )
    fig.add_trace(
        go.Scatter(
            x=ten_df["tenure_last_org_band"],
            y=ten_df["leavers"],
            mode="lines+markers",
            name="Left",
            line=dict(shape="spline", color="#C4685B", width=2.5),
            fill="tozeroy",
            fillcolor="rgba(196, 104, 91, 0.16)",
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


def render_copilot_drawer(provider: str, api_key: str) -> None:
    """Render the sticky right-hand People Analytics Copilot drawer."""
    engine_badge = (
        "Online · GPT-4o Powered"
        if provider == "openai" and api_key
        else ("Online · Gemini Powered" if provider == "gemini" and api_key else "Online · Zero Cap, Only Faxx 💯")
    )

    with st.container(border=True):
        st.markdown(
            f"""
            <div class="copilot-header">
                <div class="copilot-icon">
                    <svg width="22" height="20" viewBox="0 0 64 54" fill="none">
                        <path d="M12 31 C12 16, 23 10, 34 10 C45 10, 50 18, 50 28 L12 31 Z" fill="#FFFFFF" stroke="#242423" stroke-width="3"/>
                        <path d="M26 29 C38 26, 53 28, 59 33 C55 37, 41 37, 24 35" fill="#FFFFFF" stroke="#242423" stroke-width="3"/>
                        <path d="M32 16 L41 23 M41 16 L32 23" stroke="#E86855" stroke-width="3.2" stroke-linecap="round"/>
                    </svg>
                </div>
                <div>
                    <div style="font-weight:700;font-size:1rem;color:#242423;">NoCap HR Copilot</div>
                    <div style="font-size:0.75rem;color:#4A6B5D;font-weight:600;">
                        ● {engine_badge}
                    </div>
                </div>
            </div>
            <div style="font-size:0.78rem;color:#6B6A64;margin-bottom:0.55rem;">
                Drop any HR question — instant charts, receipts & straight faxx.
            </div>
            """,
            unsafe_allow_html=True,
        )

        if "chat_history" not in st.session_state:
            st.session_state.chat_history = []
        if "pending_question" not in st.session_state:
            st.session_state.pending_question = None

        # Fixed-height scrollable chat stream so asking multiple questions never breaks page layout
        chat_box = st.container(height=420, border=False)
        with chat_box:
            if not st.session_state.chat_history:
                st.markdown(
                    """
                    <div class="chat-bot-bubble">
                        Yo! Ask me anything about attrition, pay, tenure, or dept risk — zero cap, only verified
                        faxx 💯 What receipt are we pulling first?
                    </div>
                    """,
                    unsafe_allow_html=True,
                )
            else:
                for idx, item in enumerate(st.session_state.chat_history):
                    st.markdown(
                        f'<div class="chat-user-bubble">{html.escape(item.question)}</div>',
                        unsafe_allow_html=True,
                    )
                    st.markdown(
                        f'<div class="chat-bot-bubble">{format_bubble_html(item.explanation)}</div>',
                        unsafe_allow_html=True,
                    )
                    is_latest = idx == len(st.session_state.chat_history) - 1
                    if is_latest and item.figure is not None:
                        st.plotly_chart(
                            item.figure,
                            width="stretch",
                            config={"displayModeBar": False},
                            key=f"copilot_fig_{idx}",
                        )
                    if is_latest:
                        with st.expander("View SQL & Data Receipts", expanded=False):
                            st.code(item.executed_sql, language="sql")
                            if not item.data.empty:
                                st.dataframe(item.data, width="stretch", hide_index=True)
                            if item.caveats:
                                st.caption("Notes: " + " | ".join(item.caveats))

        # Inline input form inside the Copilot card (borderless + no overlapping Enter hint)
        with st.form("copilot_input_form", clear_on_submit=True, border=False):
            in_col, btn_col = st.columns([3.5, 1.2])
            with in_col:
                typed_q = st.text_input(
                    "Ask NoCap HR Copilot",
                    placeholder="Ask me — no cap, only faxx...",
                    label_visibility="collapsed",
                )
            with btn_col:
                submitted = st.form_submit_button("Faxx 💯", width="stretch")

        # 4 quick prompt chips (2x2 grid like the mockup)
        chip_questions = [
            ("Which dept is cooked? 🔥", "Which department has the highest attrition?"),
            ("Satisfaction vibe check", "How does job satisfaction relate to employee turnover?"),
            ("Who stays longest? ⏳", "What is the average tenure across departments?"),
            ("Top turnover culprits 💯", "What are the top factors associated with turnover?"),
        ]
        c_row1 = st.columns(2)
        c_row2 = st.columns(2)
        for i, (label, full_q) in enumerate(chip_questions):
            target_col = c_row1[i] if i < 2 else c_row2[i - 2]
            if target_col.button(label, key=f"chip_{i}", width="stretch"):
                st.session_state.pending_question = full_q

        if st.session_state.chat_history:
            if st.button("Clear conversation", key="clear_chat", width="stretch"):
                st.session_state.chat_history = []
                st.rerun()

        # Execute pending question (from chip or form submit)
        active_q = typed_q.strip() if (submitted and typed_q.strip()) else st.session_state.pending_question
        if st.session_state.pending_question:
            st.session_state.pending_question = None

        if active_q:
            prev_q = st.session_state.chat_history[-1].question if st.session_state.chat_history else None
            with st.spinner("Running read-only SQL query..."):
                res = answer_hr_question(
                    active_q,
                    provider=provider,
                    api_key=api_key,
                    previous_question=prev_q,
                )
            st.session_state.chat_history.append(res)
            st.rerun()


def render_insights_section(filters: Dict[str, List[str]]) -> None:
    insights = generate_hr_insights(filters=filters)
    for ins in insights:
        badge_cls = {
            "high": "badge-high",
            "medium": "badge-medium",
            "positive": "badge-positive",
            "info": "badge-info",
        }.get(ins.severity, "badge-info")
        caveat_html = (
            f"<div style='font-size:0.76rem;color:#6B6A64;margin-top:0.35rem;'><em>Caveat: {ins.caveat}</em></div>"
            if ins.caveat
            else ""
        )
        st.markdown(
            f"""
            <div class="insight-card">
                <span class="badge {badge_cls}">{ins.category}</span>
                <div style="font-size:0.98rem;font-weight:700;color:#242423;margin-bottom:0.25rem;">
                    {ins.title}
                </div>
                <div style="font-size:0.86rem;color:#3A3935;line-height:1.45;">
                    {ins.summary}
                </div>
                <div style="font-size:0.82rem;color:#4A6B5D;margin-top:0.4rem;font-weight:600;">
                    Recommended Action: {ins.recommendation}
                </div>
                {caveat_html}
            </div>
            """,
            unsafe_allow_html=True,
        )


def main() -> None:
    filter_options = get_filter_options()

    if "nav_view" not in st.session_state:
        st.session_state.nav_view = "Dashboard"

    # ------------------------------------------------------------------
    # LEFT NAVIGATION RAIL (Sidebar)
    # ------------------------------------------------------------------
    with st.sidebar:
        logo_path = os.path.join("assets", "nocap_hr_logo.jpg")
        if os.path.exists(logo_path):
            st.image(logo_path, width="stretch")
        st.markdown("### Navigation")
        nav_options = [
            "Dashboard",
            "Retention Flow",
            "Sentiment Hub",
            "Risk Matrix",
            "AI Insights",
        ]
        selected_nav = st.radio(
            "Workspace View",
            options=nav_options,
            index=nav_options.index(st.session_state.nav_view),
            label_visibility="collapsed",
        )
        st.session_state.nav_view = selected_nav

        st.divider()
        with st.expander("Copilot Settings", expanded=False):
            provider_label = st.selectbox(
                "NL-to-SQL Engine",
                options=[
                    "Built-in Semantic SQL",
                    "OpenAI (GPT-4o-mini)",
                    "Google Gemini (2.5 Flash)",
                ],
            )
            if provider_label.startswith("OpenAI"):
                provider = "openai"
                api_key = st.text_input(
                    "OpenAI API Key",
                    value=_get_secret("OPENAI_API_KEY"),
                    type="password",
                )
            elif provider_label.startswith("Google Gemini"):
                provider = "gemini"
                api_key = st.text_input(
                    "Gemini API Key",
                    value=_get_secret("GEMINI_API_KEY"),
                    type="password",
                )
            else:
                provider = "built-in"
                api_key = ""
            st.caption(
                "Engine: Read-only SQLite (`hr_analytics.db`, N = 1,191). Departments with N < 20 are tagged Insufficient Sample."
            )

    # ------------------------------------------------------------------
    # TOP BRAND HEADER + INLINE FILTER BAR
    # ------------------------------------------------------------------
    render_brand_header()

    f1, f2, f3, f4, f5 = st.columns([1.2, 1.3, 0.9, 1.2, 1.0])
    with f1:
        sel_sectors = st.multiselect("Sector", options=filter_options["sector"], placeholder="All Sectors", label_visibility="collapsed")
    with f2:
        sel_depts = st.multiselect("Department", options=filter_options["department"], placeholder="All Departments", label_visibility="collapsed")
    with f3:
        sel_genders = st.multiselect("Gender", options=filter_options["gender"], placeholder="All Genders", label_visibility="collapsed")
    with f4:
        sel_salaries = st.multiselect(
            "Salary Band", options=filter_options["monthly_salary_band"], placeholder="All Salary Bands", label_visibility="collapsed"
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

    # ------------------------------------------------------------------
    # MAIN 2-PANE SPLIT: ANALYTICS CANVAS (LEFT) + COPILOT DRAWER (RIGHT)
    # ------------------------------------------------------------------
    col_canvas, col_copilot = st.columns([1.95, 1.05], gap="medium")

    with col_canvas:
        sat_df = get_job_satisfaction_breakdown(filters=active_filters)
        render_kpi_cards(kpis, sat_df)
        st.markdown("<div style='height:0.75rem;'></div>", unsafe_allow_html=True)

        view = st.session_state.nav_view

        if view == "Dashboard":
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
                    if st.button("Open Department Risk Matrix (N ≥ 20)", width="stretch"):
                        st.session_state.nav_view = "Risk Matrix"
                        st.rerun()
                    if st.button("Open Retention & Overtime Flow", width="stretch"):
                        st.session_state.nav_view = "Retention Flow"
                        st.rerun()
                    if st.button("Open Sentiment & Satisfaction Hub", width="stretch"):
                        st.session_state.nav_view = "Sentiment Hub"
                        st.rerun()
                    if st.button("Open Automated AI Insights", width="stretch"):
                        st.session_state.nav_view = "AI Insights"
                        st.rerun()

            if show_insights_inline:
                st.markdown("#### Automated AI Workforce Insights")
                render_insights_section(active_filters)

        elif view == "Retention Flow":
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
                    color_discrete_map={
                        "High Risk": "#C4685B",
                        "Medium Risk": "#D4A359",
                        "Low Risk": "#4A6B5D",
                        "Insufficient Sample": "#B9B6AE",
                    },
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

        elif view == "Sentiment Hub":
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

        elif view == "Risk Matrix":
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
                    color_discrete_map={
                        "High Risk": "#C4685B",
                        "Medium Risk": "#D4A359",
                        "Low Risk": "#4A6B5D",
                        "Insufficient Sample": "#B9B6AE",
                    },
                    labels={"total_headcount": "Department Sample Size (N)", "attrition_rate_pct": "Attrition Rate (%)"},
                )
                fig_risk.add_vline(x=20, line_dash="dash", line_color="#4A6B5D", annotation_text="N = 20 Threshold")
                fig_risk.add_hline(y=kpis["attrition_rate_pct"], line_dash="dot", line_color="#242423")
                fig_risk.update_layout(height=350, plot_bgcolor="#FFFFFF", paper_bgcolor="#FFFFFF")
                st.plotly_chart(fig_risk, width="stretch")
                st.dataframe(dept_df, width="stretch", hide_index=True)

        elif view == "AI Insights":
            render_insights_section(active_filters)

    with col_copilot:
        render_copilot_drawer(provider=provider, api_key=api_key)


if __name__ == "__main__":
    main()
