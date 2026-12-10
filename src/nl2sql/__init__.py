"""
nl2sql package public API.
Preserves full backward compatibility with `from src.nl2sql import ...`.
"""

from src.nl2sql.charts import build_plotly_figure
from src.nl2sql.engine import ChatbotResponse, SUGGESTED_QUESTIONS, answer_hr_question
from src.nl2sql.llm import generate_sql_with_llm
from src.nl2sql.planner import plan_sql_deterministic
from src.nl2sql.response import explain_result_from_data, verify_explanation_numerical_consistency

__all__ = [
    "ChatbotResponse",
    "SUGGESTED_QUESTIONS",
    "answer_hr_question",
    "build_plotly_figure",
    "explain_result_from_data",
    "generate_sql_with_llm",
    "plan_sql_deterministic",
    "verify_explanation_numerical_consistency",
]
