"""
copilot.py
Sidebar AI engine configuration and the sticky right-hand HR Analytics Copilot drawer.
"""

from __future__ import annotations

import html
from typing import Tuple

import streamlit as st

from src.nl2sql import answer_hr_question
from src.ui.styles import format_bubble_html, get_secret


def render_copilot_settings() -> Tuple[str, str]:
    """Render sidebar Copilot engine settings and return (provider, api_key)."""
    with st.expander("Copilot Settings", expanded=False):
        provider_label = st.selectbox(
            "NL-to-SQL Engine",
            options=[
                "Built-in Semantic SQL (Deterministic)",
                "OpenAI GPT-4o-mini (LLM)",
                "Google Gemini 2.5 Flash (LLM)",
            ],
        )
        if provider_label.startswith("OpenAI"):
            provider = "openai"
            api_key = st.text_input("OpenAI API Key", value=get_secret("OPENAI_API_KEY"), type="password")
        elif provider_label.startswith("Google Gemini"):
            provider = "gemini"
            api_key = st.text_input("Gemini API Key", value=get_secret("GEMINI_API_KEY"), type="password")
        else:
            provider = "built-in"
            api_key = ""

        st.caption(
            "Engine: Read-only SQLite (`hr_analytics.db`, N = 1,191). Departments with N < 20 are tagged Insufficient Sample."
        )
    return provider, api_key


def render_copilot_drawer(provider: str, api_key: str) -> None:
    """Render the sticky right-hand People Analytics Copilot drawer."""
    engine_badge = (
        "Online · OpenAI GPT-4o-mini (LLM)"
        if provider == "openai" and api_key
        else (
            "Online · Gemini 2.5 Flash (LLM)"
            if provider == "gemini" and api_key
            else "Online · Deterministic Semantic SQL (Offline)"
        )
    )

    with st.container(border=True):
        st.markdown(
            f"""
            <div class="copilot-header">
                <div class="copilot-icon">
                    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#4A6B5D" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                        <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>
                    </svg>
                </div>
                <div>
                    <div style="font-weight:700;font-size:1rem;color:#242423;">HR Analytics Copilot</div>
                    <div style="font-size:0.75rem;color:#4A6B5D;font-weight:600;">
                        ● {engine_badge}
                    </div>
                </div>
            </div>
            <div style="font-size:0.78rem;color:#6B6A64;margin-bottom:0.55rem;">
                Natural-language queries translated into validated read-only SQLite analytics.
            </div>
            """,
            unsafe_allow_html=True,
        )

        if "chat_history" not in st.session_state:
            st.session_state.chat_history = []
        if "pending_question" not in st.session_state:
            st.session_state.pending_question = None

        chat_box = st.container(height=420, border=False)
        with chat_box:
            if not st.session_state.chat_history:
                st.markdown(
                    """
                    <div class="chat-bot-bubble">
                        Hello! Ask any question about attrition, compensation, tenure, or departmental risk.
                        Every response executes a validated, read-only SQL query against the workforce database.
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
                        with st.expander("View Executed SQL & Query Results", expanded=False):
                            st.caption(f"Engine: {item.engine_used} · Rows returned: {len(item.data)}")
                            st.code(item.executed_sql, language="sql")
                            if not item.data.empty:
                                st.dataframe(item.data, width="stretch", hide_index=True)
                            if item.caveats:
                                st.caption("Notes: " + " | ".join(item.caveats))

        with st.form("copilot_input_form", clear_on_submit=True, border=False):
            in_col, btn_col = st.columns([3.5, 1.2])
            with in_col:
                typed_q = st.text_input(
                    "Ask HR Analytics Copilot",
                    placeholder="Ask an HR analytics question...",
                    label_visibility="collapsed",
                )
            with btn_col:
                submitted = st.form_submit_button("Ask Copilot", width="stretch")

        chip_questions = [
            ("Highest attrition department", "Which department has the highest attrition?"),
            ("Job satisfaction vs. turnover", "How does job satisfaction relate to employee turnover?"),
            ("Average tenure by department", "What is the average tenure across departments?"),
            ("Top turnover drivers", "What are the top factors associated with turnover?"),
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

        active_q = typed_q.strip() if (submitted and typed_q.strip()) else st.session_state.pending_question
        if st.session_state.pending_question:
            st.session_state.pending_question = None

        if active_q:
            history_payload = [
                {
                    "question": h.question,
                    "sql": h.executed_sql,
                    "explanation": h.explanation,
                }
                for h in st.session_state.chat_history
            ]
            with st.spinner("Running read-only SQL query..."):
                res = answer_hr_question(
                    active_q,
                    provider=provider,
                    api_key=api_key,
                    conversation_history=history_payload,
                )
            st.session_state.chat_history.append(res)
            st.rerun()
