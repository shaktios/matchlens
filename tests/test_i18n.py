import pytest

from matchlens import charts
from matchlens.i18n import date, language, number, tr
from matchlens.ui import display_metric, round_label


@pytest.mark.parametrize(("locale", "expected"), [
    ("nb", ("18.12.2022", "1\u00a0234,50", "92,5\u00a0%", "Andre omgang", "Serierunde 3")),
    ("en", ("2022-12-18", "1,234.50", "92.5%", "Second half", "Matchday 3")),
])
def test_localized_formats(locale, expected):
    token = language.set(locale)
    try:
        actual = (
            date("2022-12-18"), number(1234.5, 2), display_metric("Pass completion %", 92.5),
            tr("Second half"), round_label("Matchday 3"),
        )
        assert actual == expected
        assert tr("{count} located events", count=2).startswith("2 ")
        assert number(float("nan")) == "—"
    finally:
        language.reset(token)


def test_dark_chart_labels_and_separators_follow_bokmal():
    import pandas as pd

    locale = language.set("nb")
    theme = charts.palette.set(charts.DARK)
    attribution = charts.source.set("Club upload")
    try:
        fig = charts.distribution_chart({"Norge": pd.Series({"Left": 2})}, {"Norge": charts.DARK.teams[0]})
        assert list(fig.data[0].x) == ["Venstre"]
        assert "Hendelser" in fig.data[0].hovertemplate
        assert fig.layout.separators == ",\u00a0"
        assert fig.layout.paper_bgcolor == charts.DARK.background
        assert "Klubbens data" in fig.layout.annotations[0].text
        assert not fig.layout.images
    finally:
        language.reset(locale)
        charts.palette.reset(theme)
        charts.source.reset(attribution)
