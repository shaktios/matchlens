"""Public providers and the contract shared by the match selector."""

import json
from typing import Protocol, runtime_checkable
from urllib.request import urlopen

import pandas as pd
import streamlit as st

from . import analysis, data

OPENFOOTBALL_INDEX = "https://openfootball.github.io/europe/index.html"
OPENFOOTBALL_BASE = "https://openfootball.github.io/europe"
NORWEGIAN_COMPETITIONS = {
    "no1": ("Eliteserien", (2023, 2024, 2025)),
    "no2": ("OBOS-ligaen", (2025,)),
    "no3": ("PostNord-ligaen (2. divisjon)", ()),
    "no4": ("Norsk Tipping-ligaen (3. divisjon)", ()),
    "regional": ("4. divisjon and lower regional divisions", ()),
    "now1": ("Toppserien", ()),
    "now2": ("Women's 1. divisjon", ()),
    "nocup": ("NM men", (2025,)),
    "nowcup": ("NM women", ()),
}


@runtime_checkable
class EventProvider(Protocol):
    """Recorded events. A results provider can omit this capability entirely."""

    def events(self, match_id) -> pd.DataFrame: ...


class StatsBombProvider:
    source_url = data.OPEN_DATA
    competitions = staticmethod(data.competitions)
    matches = staticmethod(data.matches)
    lineups = staticmethod(data.lineups)
    events = staticmethod(data.match_events)


def openfootball_matches(payload) -> pd.DataFrame:
    if not isinstance(payload, dict) or not isinstance(payload.get("matches"), list):
        raise data.DataUnavailable("The source returned an unrecognized fixture file.")
    records = []
    for index, match in enumerate(payload["matches"]):
        if not isinstance(match, dict) or not match.get("team1") or not match.get("team2"):
            continue
        scores = match.get("score")
        penalties = None
        if isinstance(scores, dict):
            penalties = scores.get("p")
            scores = scores.get("et") or scores.get("ft")
        home, away = scores if _score_pair(scores) else (None, None)
        records.append({
            "match_id": index,
            "match_date": match.get("date"),
            "home_team": match["team1"],
            "away_team": match["team2"],
            "home_score": home,
            "away_score": away,
            "round": match.get("round"),
            "penalties": penalties if _score_pair(penalties) else None,
        })
    if not records:
        return pd.DataFrame()
    return pd.DataFrame(records).sort_values(["match_date", "match_id"], ascending=False)


def _score_pair(scores):
    return isinstance(scores, list) and len(scores) == 2 and all(type(value) is int and value >= 0 for value in scores)


@st.cache_data(ttl=86400, max_entries=16, show_spinner=False)
def norwegian_matches(competition_id, season_id) -> pd.DataFrame:
    if competition_id not in NORWEGIAN_COMPETITIONS or season_id not in NORWEGIAN_COMPETITIONS[competition_id][1]:
        return pd.DataFrame()
    url = f"{OPENFOOTBALL_BASE}/norway_{season_id}_{competition_id}.json"
    try:
        with urlopen(url, timeout=12) as response:
            payload = json.load(response)
    except (OSError, ValueError) as exc:
        raise data.DataUnavailable("Could not load the Norwegian fixture file.") from exc
    return openfootball_matches(payload)


class OpenFootballProvider:
    source_url = OPENFOOTBALL_INDEX
    matches = staticmethod(norwegian_matches)

    def competitions(self):
        # Keep uncovered competitions discoverable so users can see where to find fixtures.
        catalog = pd.DataFrame.from_records([
            {
                "competition_id": code, "competition_name": name, "season_id": year,
                "season_name": str(year) if year is not None else None,
                "country_name": "Norway",
            }
            for code, (name, years) in NORWEGIAN_COMPETITIONS.items()
            for year in years or (None,)
        ])
        catalog["season_id"] = catalog["season_id"].astype("Int64")
        return catalog


def event_capabilities(events: pd.DataFrame) -> set[str]:
    """Discover analysis prerequisites from the complete match, before UI filtering."""
    pass_events = analysis.passes(events)
    shots = analysis.shots(events)
    pass_locations = pass_events.dropna(subset=["x", "y", "end_x", "end_y"])
    completed = analysis.completed(pass_locations)
    imported = events.attrs.get("imported", False)
    checks = {
        "passes": not pass_events.empty,
        "pass_outcomes": not pass_events.empty and not pass_events["pass_outcome"].eq("Unrecorded").any(),
        "pass_locations": not pass_locations.empty,
        "progressive": not pass_locations.empty and (not events.attrs.get("flat") or pass_events["pass_type"].notna().all()),
        "network": not pass_locations.loc[completed].dropna(subset=["player_id", "recipient_id"]).empty,
        "shots": not shots.empty,
        "shot_outcomes": not shots.empty and shots["shot_outcome"].notna().all(),
        "xg": shots["xg"].notna().any(),
        "shot_assists": not imported or events.attrs.get("shot_assists_recorded", False),
        "dribbles": not imported or (
            events["type"].eq("Dribble").any()
            and events.loc[events["type"].eq("Dribble"), "dribble_outcome"].notna().all()
        ),
        "players": events["player_id"].notna().any(),
    }
    return {capability for capability, available in checks.items() if available}
