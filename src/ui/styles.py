"""
styles.py
Editorial Warm-Sage & Alabaster CSS theme, shared palettes, secrets lookup, and HTML escaping helpers.
"""

from __future__ import annotations

import html
import os
import re

import streamlit as st

from src.nl2sql.charts import RISK_COLOR_MAP  # Shared risk-tier color mapping


EDITORIAL_CSS = """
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
"""


def inject_styles() -> None:
    """Inject the Editorial Warm-Sage & Alabaster CSS into the Streamlit page."""
    st.markdown(EDITORIAL_CSS, unsafe_allow_html=True)


def get_secret(key: str) -> str:
    """Read an API key from Streamlit Cloud secrets first, then environment variables."""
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
