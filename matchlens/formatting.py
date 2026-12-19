"""Display dates and numbers consistently in tables and charts."""

import pandas as pd


def number(value, decimals=0) -> str:
    return "—" if pd.isna(value) else f"{value:,.{decimals}f}"


def date(value) -> str:
    parsed = pd.to_datetime(value, errors="coerce")
    return "Match date unavailable" if pd.isna(parsed) else parsed.strftime("%Y-%m-%d")
