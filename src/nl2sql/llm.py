"""
llm.py
Shared JSON HTTP client and OpenAI / Google Gemini integrations for NL-to-SQL and explanations.
"""

from __future__ import annotations

import json
import os
import urllib.request
from typing import Any, Dict, List, Optional

from src.database import get_schema_summary


def _post_json(url: str, payload: Dict[str, Any], headers: Dict[str, str], timeout: int = 20) -> Dict[str, Any]:
    """Execute a JSON HTTP POST request via standard library urllib."""
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def call_llm_chat(
    provider: str,
    api_key: str,
    system_prompt: str,
    user_prompt: str,
    model: Optional[str] = None,
) -> str:
    """Dispatch a single-turn chat completion request to OpenAI or Google Gemini."""
    if provider == "openai":
        base_url = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1")
        body = _post_json(
            url=f"{base_url}/chat/completions",
            payload={
                "model": model or "gpt-4o-mini",
                "temperature": 0.0,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            },
            headers={"Authorization": f"Bearer {api_key}"},
        )
        return body["choices"][0]["message"]["content"].strip()

    if provider == "gemini":
        chosen_model = model or "gemini-2.5-flash"
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{chosen_model}:generateContent?key={api_key}"
        )
        body = _post_json(
            url=url,
            payload={
                "system_instruction": {"parts": [{"text": system_prompt}]},
                "contents": [{"parts": [{"text": user_prompt}]}],
                "generationConfig": {"temperature": 0.0},
            },
            headers={},
        )
        return body["candidates"][0]["content"]["parts"][0]["text"].strip()

    raise ValueError(f"Unsupported LLM provider: {provider}")


def format_conversation_context(history: List[Dict[str, str]], max_turns: int = 5) -> str:
    """Format recent conversation turns for LLM multi-turn context."""
    if not history:
        return ""
    lines = ["Prior Conversation Context (most recent last):"]
    for idx, turn in enumerate(history[-max_turns:], start=1):
        lines.append(f"Turn {idx} Question: {turn['question']}")
        if turn.get("sql"):
            compact_sql = " ".join(turn["sql"].split())[:320]
            lines.append(f"Turn {idx} SQL: {compact_sql}")
        if turn.get("explanation"):
            lines.append(f"Turn {idx} Finding: {turn['explanation'][:240]}")
    return "\n".join(lines)


def generate_sql_with_llm(
    question: str,
    provider: str,
    api_key: str,
    db_path: Optional[str] = None,
    conversation_history: Optional[List[Dict[str, str]]] = None,
) -> str:
    """Ask the configured LLM to translate the question into a single SQLite SELECT query."""
    schema_text = get_schema_summary(db_path)
    system_prompt = (
        "You are a senior HR Data Analyst writing SQLite SQL.\n"
        "Return ONLY a single valid SQLite SELECT or WITH query—no markdown, no explanation.\n"
        "Rules:\n"
        "1. Query ONLY the approved table `employees` (or CTEs derived from `employees`).\n"
        "2. Never use INSERT, UPDATE, DELETE, DROP, ALTER, CREATE, PRAGMA, RECURSIVE, or multiple statements.\n"
        "3. Always include COUNT(*) AS headcount, SUM(is_attrition) AS leavers, and "
        "ROUND(AVG(is_attrition) * 100.0, 2) AS attrition_rate_pct when aggregating attrition.\n"
        "4. Use exact column names and categorical values from the schema.\n"
        "5. For department-level risk or highest attrition, include a sample threshold check "
        "(e.g., flag COUNT(*) < 20 or order N >= 20 reliable departments first).\n"
        "6. If prior conversation turns are provided, resolve follow-up references (e.g., 'why', 'them', "
        "'filter to female') using that conversation context.\n\n"
        f"{schema_text}"
    )
    history_block = format_conversation_context(conversation_history or [])
    user_prompt = f"{history_block}\n\nCurrent Question: {question}" if history_block else question
    return call_llm_chat(provider=provider, api_key=api_key, system_prompt=system_prompt, user_prompt=user_prompt)
