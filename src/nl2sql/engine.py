"""
engine.py
End-to-end NL-to-SQL orchestration pipeline for the HR Analytics Copilot.
"""

from __future__ import annotations

import sqlite3
import urllib.error
from dataclasses import dataclass
from typing import Dict, List, Optional

import pandas as pd
import plotly.graph_objects as go

from src.database import UnsafeSQLError, execute_read_only_query
from src.nl2sql.charts import build_plotly_figure
from src.nl2sql.llm import generate_sql_with_llm
from src.nl2sql.planner import normalize_history, plan_sql_deterministic
from src.nl2sql.response import explain_result_from_data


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

    history = normalize_history(conversation_history, previous_question)
    caveats: List[str] = []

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
            chart_type = (
                "metric"
                if len(df) == 1 and len(df.columns) >= 3
                else ("horizontal_bar" if len(df) > 8 else "bar")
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
                sql=candidate_sql,
                executed_sql=executed_sql,
                data=df,
                explanation=explanation,
                chart_type=chart_type,
                figure=figure,
                engine_used=provider,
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
        engine_used="semantic-sql",
        caveats=caveats,
    )
