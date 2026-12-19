import pandas as pd
from streamlit.testing.v1 import AppTest

from matchlens import ui


def test_opening_match_and_manual_selection(monkeypatch):
    catalog = pd.DataFrame([{
        "competition_id": 43, "competition_name": "FIFA World Cup",
        "season_id": 106, "season_name": "2022",
    }])
    schedule = pd.DataFrame([
        {"match_id": 3869685, "match_date": "2022-12-18", "home_team": "Argentina", "away_team": "France"},
        {"match_id": 3857291, "match_date": "2022-11-23", "home_team": "Spain", "away_team": "Costa Rica"},
    ])
    monkeypatch.setattr(ui.providers.StatsBombProvider, "competitions", lambda self: catalog)
    monkeypatch.setattr(ui.providers.StatsBombProvider, "matches", lambda self, competition, season: schedule)
    app = AppTest.from_string("""
from matchlens.ui import select_match
from matchlens.providers import StatsBombProvider

select_match(StatsBombProvider(), "statsbomb")
""").run()
    key = "match_statsbomb_43_106"
    assert app.selectbox(key=key).value == 3857291
    app.selectbox(key=key).select(3869685).run()
    assert app.selectbox(key=key).value == 3869685


def test_team_filter_lists_home_and_away_matches_and_resets_invalid_selection(monkeypatch):
    catalog = pd.DataFrame([{
        "competition_id": 2, "competition_name": "Premier League", "country_name": "England",
        "competition_gender": "male", "season_id": 27, "season_name": "2015/2016",
    }])
    schedule = pd.DataFrame([
        {"match_id": 3, "match_date": "2016-05-15", "home_team": "Arsenal", "away_team": "Aston Villa"},
        {"match_id": 2, "match_date": "2016-05-07", "home_team": "Leicester City", "away_team": "Everton"},
        {"match_id": 1, "match_date": "2016-05-01", "home_team": "Manchester United", "away_team": "Leicester City"},
    ])
    monkeypatch.setattr(ui.providers.StatsBombProvider, "competitions", lambda self: catalog)
    monkeypatch.setattr(ui.providers.StatsBombProvider, "matches", lambda self, competition, season: schedule)
    app = AppTest.from_string("""
from matchlens.ui import select_match
from matchlens.providers import StatsBombProvider
import streamlit as st

match_id, _, _, _, schedule = select_match(StatsBombProvider(), "statsbomb")
st.write(str(match_id))
st.dataframe(schedule)
""").run()
    team_key = "schedule_team_statsbomb_2_27"
    match_key = "match_statsbomb_2_27"
    assert not app.exception
    assert app.selectbox(key=match_key).value == 3
    assert app.selectbox(key=team_key).options == [
        "All teams", "Arsenal", "Aston Villa", "Everton", "Leicester City", "Manchester United",
    ]

    app.selectbox(key=team_key).select("Leicester City").run()
    assert not app.exception
    assert len(app.selectbox(key=match_key).options) == 2
    assert app.markdown[0].value == "2"
    assert app.dataframe[0].value.index.tolist() == [2, 1]

    app.selectbox(key=match_key).select(1).run()
    app.selectbox(key=team_key).select("").run()
    assert not app.exception
    assert app.markdown[0].value == "1"
    assert app.dataframe[0].value.index.tolist() == [3, 2, 1]
