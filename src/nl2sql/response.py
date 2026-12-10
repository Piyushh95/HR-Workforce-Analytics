"""
response.py
Data-grounded explanation generator and numerical consistency verifier for LLM outputs.
"""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Set, Tuple
import pandas as pd

from src.nl2sql.llm import call_llm_chat, format_conversation_context


def verify_explanation_numerical_consistency(
    explanation: str,
    df: pd.DataFrame,
    question: str = "",
) -> Tuple[bool, List[float]]:
    """
    Verify that numbers cited in an LLM-generated explanation exist in (or are
    directly derived from) the returned SQL DataFrame or the user's question.
    Returns (is_consistent, ungrounded_numbers).
    """
    if not explanation or df.empty:
        return True, []

    grounded: Set[float] = {float(len(df)), 3.0, 20.0, 100.0}

    for match in re.findall(r"\b\d+(?:,\d{3})*(?:\.\d+)?\b", question):
        grounded.add(float(match.replace(",", "")))

    for col in df.columns:
        if pd.api.types.is_numeric_dtype(df[col]):
            series = pd.to_numeric(df[col], errors="coerce").dropna()
            if series.empty:
                continue
            for v in series.tolist():
                fv = float(v)
                grounded.update({fv, round(fv, 0), round(fv, 1), round(fv, 2)})
            total = float(series.sum())
            spread = float(series.max() - series.min())
            grounded.update(
                {total, round(total, 1), round(total, 2), spread, round(spread, 1), round(spread, 2)}
            )
        else:
            for cell in df[col].dropna().astype(str):
                for match in re.findall(r"\b\d+(?:,\d{3})*(?:\.\d+)?\b", cell):
                    grounded.add(float(match.replace(",", "")))

    cleaned_exp = re.sub(r"(?m)^\s*\d+\.\s+", "", explanation)
    cleaned_exp = re.sub(r"/\s*3(?:\.0+)?\b", "", cleaned_exp)

    ungrounded: List[float] = []
    for match in re.findall(r"-?\d+(?:,\d{3})*(?:\.\d+)?", cleaned_exp):
        num = abs(float(match.replace(",", "")))
        matched = any(abs(num - g) <= (1.0 if abs(g) >= 100 else 0.15) for g in grounded)
        if not matched:
            ungrounded.append(float(match.replace(",", "")))

    return (len(ungrounded) == 0), ungrounded


def explain_result_from_data(
    question: str,
    df: pd.DataFrame,
    caveats: List[str],
    provider: str = "built-in",
    api_key: Optional[str] = None,
    conversation_history: Optional[List[Dict[str, str]]] = None,
) -> str:
    """
    Generate an executive plain-English explanation grounded strictly in executed SQL rows.
    If an LLM produces ungrounded numbers, rejects it and falls back to deterministic summary.
    """
    if df.empty:
        return "The SQL query returned 0 matching rows in `hr_analytics.db`. Try broadening your filters or question."

    if provider in ("openai", "gemini") and api_key:
        try:
            preview_csv = df.head(25).to_csv(index=False)
            history_block = format_conversation_context(conversation_history or [], max_turns=3)
            sys_prompt = (
                "You are an enterprise HR Analytics Copilot writing concise executive summaries.\n"
                "STRICT GROUNDING RULE: Cite ONLY numbers and categories present in the provided SQL result table. "
                "Do not invent, extrapolate, or assume external facts. Keep the answer clear and objective in 2-4 sentences."
            )
            usr_prompt = (
                f"{history_block}\n\nQuestion: {question}\n\nSQL Result Table:\n{preview_csv}"
                if history_block
                else f"Question: {question}\n\nSQL Result Table:\n{preview_csv}"
            )
            llm_text = call_llm_chat(
                provider=provider, api_key=api_key, system_prompt=sys_prompt, user_prompt=usr_prompt
            )
            is_consistent, ungrounded = verify_explanation_numerical_consistency(
                llm_text, df, question=question
            )
            if is_consistent:
                return llm_text
            caveats.append(
                f"LLM explanation rejected by numerical consistency verifier (ungrounded values: {ungrounded}); "
                "displayed verified data-grounded summary instead."
            )
        except Exception:
            caveats.append("LLM explanation unavailable; displayed verified data-grounded summary instead.")

    if len(df) == 1 and "total_headcount" in df.columns:
        r = df.iloc[0]
        parts = [
            f"Across **{int(r['total_headcount']):,}** matching employees, **{int(r['total_leavers']):,}** "
            f"reported attrition (**{r['attrition_rate_pct']}%**), while **{int(r['total_retained']):,}** were retained."
        ]
        if "avg_estimated_tenure_years" in df.columns:
            parts.append(
                f"Estimated average tenure is **{r['avg_estimated_tenure_years']} years** and "
                f"estimated average monthly pay is **SAR {float(r['avg_estimated_salary_sar']):,.0f}**."
            )
        return " ".join(parts)

    if "factor_name" in df.columns and "attrition_spread_pp" in df.columns:
        top3 = df.head(3)
        highlights = [
            f"**{row['factor_name']}** ({row['attrition_spread_pp']} pp spread: "
            f"{row['highest_risk_group']} vs. {row['lowest_risk_group']})"
            for _, row in top3.iterrows()
        ]
        return (
            "The strongest factors associated with employee turnover (ranked by attrition-rate spread "
            "across groups with N >= 20) are: " + "; ".join(highlights) + "."
        )

    dim_col = df.columns[0]
    if "unpaid_ot_pct" in df.columns and "recognition_pct" in df.columns and dim_col == "department":
        best = df.sort_values("attrition_rate_pct", ascending=True).iloc[0]
        worst = df.sort_values("attrition_rate_pct", ascending=False).iloc[0]
        return (
            f"Among eligible departments (N >= 20), **{best['department']}** records the lowest attrition at "
            f"**{best['attrition_rate_pct']}%** with **{best['avg_satisfaction_score']}/3** satisfaction, "
            f"**{best['recognition_pct']}%** recognition, and **{best['unpaid_ot_pct']}%** unpaid overtime. "
            f"By contrast, **{worst['department']}** records **{worst['attrition_rate_pct']}%** attrition, "
            f"**{worst['avg_satisfaction_score']}/3** satisfaction, and **{worst['unpaid_ot_pct']}%** unpaid overtime."
        )

    if "attrition_rate_pct" in df.columns and "headcount" in df.columns:
        if "tenure" in question.lower() and "avg_estimated_tenure_years" in df.columns:
            hi = df.sort_values("avg_estimated_tenure_years", ascending=False).iloc[0]
            lo = df.sort_values("avg_estimated_tenure_years", ascending=True).iloc[0]
            return (
                f"**{hi[dim_col]}** reports the longest estimated average tenure at "
                f"**{hi['avg_estimated_tenure_years']} years** (n={int(hi['headcount'])}), whereas "
                f"**{lo[dim_col]}** reports the shortest at **{lo['avg_estimated_tenure_years']} years** "
                f"(n={int(lo['headcount'])})."
            )

        if dim_col == "department" and (df["headcount"] >= 20).any():
            eligible = df[df["headcount"] >= 20]
            top_el = eligible.sort_values("attrition_rate_pct", ascending=False).iloc[0]
            low_el = eligible.sort_values("attrition_rate_pct", ascending=True).iloc[0]
            small_top = df[df["headcount"] < 20].sort_values("attrition_rate_pct", ascending=False)
            msg = (
                f"Among departments meeting the minimum sample threshold (**N >= 20**), **{top_el[dim_col]}** "
                f"reports the highest attrition at **{top_el['attrition_rate_pct']}%** ({int(top_el['leavers'])}/"
                f"{int(top_el['headcount'])}), while **{low_el[dim_col]}** reports the lowest at "
                f"**{low_el['attrition_rate_pct']}%** ({int(low_el['leavers'])}/{int(low_el['headcount'])})."
            )
            if not small_top.empty:
                s0 = small_top.iloc[0]
                msg += (
                    f" Smaller departments with N < 20 (such as **{s0[dim_col]}** at "
                    f"**{s0['attrition_rate_pct']}%**, n={int(s0['headcount'])}) are flagged as "
                    f"**Insufficient Sample** to prevent small-sample distortion."
                )
            return msg

        hi = df.sort_values("attrition_rate_pct", ascending=False).iloc[0]
        lo = df.sort_values("attrition_rate_pct", ascending=True).iloc[0]
        return (
            f"Across **{len(df)}** {dim_col.replace('_', ' ')} group(s), **{hi[dim_col]}** reports the "
            f"highest attrition rate at **{hi['attrition_rate_pct']}%** ({int(hi['leavers'])}/"
            f"{int(hi['headcount'])}), while **{lo[dim_col]}** reports the lowest at "
            f"**{lo['attrition_rate_pct']}%** ({int(lo['leavers'])}/{int(lo['headcount'])})."
        )

    return f"Query returned **{len(df)}** row(s) across columns: {', '.join(df.columns)}."
