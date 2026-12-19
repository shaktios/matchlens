import pandas as pd
from streamlit.testing.v1 import AppTest

from matchlens import charts
from matchlens.formatting import date, number
from matchlens.ui import display_metric


def test_english_formats():
    assert date("2022-12-18") == "2022-12-18"
    assert date(None) == "Match date unavailable"
    assert number(1234.5, 2) == "1,234.50"
    assert display_metric("Pass completion %", 92.5) == "92.5%"
    assert number(float("nan")) == "—"


def test_sidebar_offers_only_event_sources():
    app = AppTest.from_string("from matchlens.ui import select_source\nselect_source()").run()
    assert not app.exception
    assert [widget.label for widget in app.sidebar.selectbox] == ["Data source"]
    assert app.sidebar.selectbox[0].options == ["StatsBomb Open Data", "Upload club events"]


def test_dark_chart_labels_and_separators():
    theme = charts.palette.set(charts.DARK)
    attribution = charts.source.set("Club upload")
    try:
        fig = charts.distribution_chart({"Argentina": pd.Series({"Left": 2})}, {"Argentina": charts.DARK.teams[0]})
        assert list(fig.data[0].x) == ["Left"]
        assert "Events" in fig.data[0].hovertemplate
        assert fig.layout.separators == ".,"
        assert fig.layout.paper_bgcolor == charts.DARK.background
        assert "Club upload" in fig.layout.annotations[0].text
        assert not fig.layout.images
    finally:
        charts.palette.reset(theme)
        charts.source.reset(attribution)
