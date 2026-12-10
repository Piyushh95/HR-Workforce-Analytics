"""
charts.py
Plotly visualization builder for NL-to-SQL query results.
"""

from __future__ import annotations

from typing import Optional
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go


RISK_COLOR_MAP = {
    "High Risk": "#C4685B",
    "Medium Risk": "#D4A359",
    "Low Risk": "#4A6B5D",
    "Insufficient Sample": "#B9B6AE",
    "Eligible (N>=20)": "#4A6B5D",
    "Insufficient Sample (<20)": "#B9B6AE",
}


def build_plotly_figure(df: pd.DataFrame, chart_type: str, question: str) -> Optional[go.Figure]:
    """Generate a clean Plotly chart tailored to the SQL result DataFrame."""
    if df.empty or chart_type in ("metric", "table"):
        return None

    str_cols = [c for c in df.columns if df[c].dtype == "object" or pd.api.types.is_string_dtype(df[c])]
    num_cols = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c])]
    if not str_cols or not num_cols:
        return None

    dim_col = str_cols[0]
    preferred_metrics = [
        "attrition_spread_pp",
        "attrition_rate_pct",
        "avg_estimated_tenure_years",
        "avg_estimated_salary_sar",
        "avg_satisfaction_score",
        "headcount",
    ]
    metric_col = next((m for m in preferred_metrics if m in num_cols), num_cols[0])

    plot_df = df.head(20).copy()
    color_col = (
        "risk_classification"
        if "risk_classification" in plot_df.columns
        else ("sample_status" if "sample_status" in plot_df.columns else None)
    )
    hover_cols = [c for c in ["headcount", "leavers", "attrition_rate_pct"] if c in plot_df.columns]

    is_horizontal = chart_type == "horizontal_bar" or len(plot_df) > 8
    if is_horizontal:
        plot_df = plot_df.iloc[::-1]
        fig = px.bar(
            plot_df,
            x=metric_col,
            y=dim_col,
            orientation="h",
            color=color_col,
            color_discrete_map=RISK_COLOR_MAP if color_col else None,
            color_discrete_sequence=["#4A6B5D"] if not color_col else None,
            text=metric_col,
            hover_data=hover_cols,
        )
        fig.update_layout(height=max(240, min(380, len(plot_df) * 22 + 60)))
    else:
        fig = px.bar(
            plot_df,
            x=dim_col,
            y=metric_col,
            color=color_col,
            color_discrete_map=RISK_COLOR_MAP if color_col else None,
            color_discrete_sequence=["#4A6B5D"] if not color_col else None,
            text=metric_col,
            hover_data=hover_cols,
        )
        fig.update_layout(height=230)

    nice_y = {
        "attrition_rate_pct": "Attrition Rate (%)",
        "attrition_spread_pp": "Turnover Spread (pp)",
        "avg_estimated_tenure_years": "Avg Tenure (yrs)",
        "avg_estimated_salary_sar": "Avg Salary (SAR)",
        "avg_satisfaction_score": "Avg Satisfaction (/3)",
        "headcount": "Employees",
    }.get(metric_col, metric_col.replace("_", " ").title())

    fig.update_traces(textposition="outside")
    fig.update_layout(
        plot_bgcolor="#FFFFFF",
        paper_bgcolor="#FFFFFF",
        font=dict(color="#242423", size=11),
        margin=dict(l=8, r=16, t=18, b=8),
        legend_title_text="",
        xaxis_title=nice_y if is_horizontal else "",
        yaxis_title="" if is_horizontal else nice_y,
    )
    return fig
