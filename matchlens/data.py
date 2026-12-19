"""Read public StatsBomb JSON through StatsBombPy and normalize it for analysis."""

from collections.abc import Callable

import numpy as np
import pandas as pd
import streamlit as st
from statsbombpy import sb

OPEN_DATA = "https://github.com/statsbomb/open-data"
PERIOD_MINUTES = {1: 45, 2: 45, 3: 15, 4: 15}
PERIOD_NAMES = {1: "First half", 2: "Second half", 3: "Extra time · first half", 4: "Extra time · second half"}
# Current StatsBombPy uses credential values to choose the authenticated client.
PUBLIC = {"user": None, "passwd": None}


class DataUnavailable(RuntimeError):
    pass


def _request(fetch: Callable, **kwargs):
    try:
        return fetch(creds=PUBLIC, **kwargs)
    except Exception as exc:
        raise DataUnavailable("Match data didn’t load.") from exc


@st.cache_data(ttl=86400, max_entries=1, show_spinner=False)
def competitions() -> pd.DataFrame:
    data = _request(sb.competitions)
    if not {"competition_id", "season_id", "competition_name", "season_name"} <= set(data.columns):
        raise DataUnavailable("The list of competitions didn’t load.")
    return data


@st.cache_data(ttl=86400, max_entries=16, show_spinner=False)
def matches(competition_id: int, season_id: int) -> pd.DataFrame:
    data = _request(sb.matches, competition_id=competition_id, season_id=season_id)
    if not data.empty and {"match_id", "match_date", "home_team", "away_team"} <= set(data.columns):
        return data.sort_values(["match_date", "match_id"], ascending=False)
    return pd.DataFrame()


@st.cache_data(ttl=86400, max_entries=8, show_spinner=False)
def match_events(match_id: int) -> pd.DataFrame:
    raw = _request(sb.events, match_id=match_id, fmt="dict")
    if not raw:
        raise DataUnavailable("No events found. Try another match.")
    result = normalize_events(raw.values())
    if result.empty:
        raise DataUnavailable("This match has no events from normal time or extra time.")
    return result


@st.cache_data(ttl=86400, max_entries=8, show_spinner=False)
def lineups(match_id: int) -> dict:
    return _request(sb.lineups, match_id=match_id, fmt="dict") or {}


def _point(location):
    if isinstance(location, (list, tuple)) and len(location) >= 2:
        x, y = location[:2]
        if isinstance(x, (int, float)) and isinstance(y, (int, float)) and 0 <= x <= 120 and 0 <= y <= 80:
            return x, y
    return np.nan, np.nan


def normalize_events(raw_events) -> pd.DataFrame:
    records = []
    shootout = {}
    shootout_complete = True
    for event in raw_events:
        period = event.get("period")
        if period == 5 and (event.get("type") or {}).get("name") == "Shot":
            team = (event.get("team") or {}).get("name")
            outcome = ((event.get("shot") or {}).get("outcome") or {}).get("name")
            if not team or outcome in (None, "", "Unknown"):
                shootout_complete = False
            else:
                shootout[team] = shootout.get(team, 0) + int(outcome == "Goal")
        if period not in PERIOD_MINUTES or event.get("index") is None:
            continue
        event_type = event.get("type", {}).get("name")
        player = event.get("player") or {}
        pass_data = event.get("pass") or {}
        shot = event.get("shot") or {}
        sub = (event.get("substitution") or {}).get("replacement") or {}
        x, y = _point(event.get("location"))
        end_x, end_y = _point(pass_data.get("end_location"))
        records.append({
            "id": event.get("id"),
            "event_index": event["index"],
            "period": period,
            "timestamp": event.get("timestamp"),
            "minute": event.get("minute", 0),
            "second": event.get("second", 0),
            "type": event_type,
            "team": (event.get("team") or {}).get("name"),
            "player_id": player.get("id"),
            "player": player.get("name"),
            "x": x,
            "y": y,
            "end_x": end_x,
            "end_y": end_y,
            "recipient_id": (pass_data.get("recipient") or {}).get("id"),
            "recipient": (pass_data.get("recipient") or {}).get("name"),
            "pass_outcome": (pass_data.get("outcome") or {}).get("name"),
            "pass_type": (pass_data.get("type") or {}).get("name"),
            "shot_assist": bool(pass_data.get("shot_assist") or pass_data.get("goal_assist") or pass_data.get("assisted_shot_id")),
            "shot_outcome": (shot.get("outcome") or {}).get("name"),
            "shot_type": (shot.get("type") or {}).get("name"),
            "xg": shot.get("statsbomb_xg"),
            "dribble_outcome": ((event.get("dribble") or {}).get("outcome") or {}).get("name"),
            "replacement_id": sub.get("id"),
            "replacement": sub.get("name"),
            "starting_xi": ((event.get("tactics") or {}).get("lineup") or []) if event_type == "Starting XI" else [],
            "dismissal": any(
                ((event.get(key) or {}).get("card") or {}).get("name") in {"Red Card", "Second Yellow"}
                for key in ("foul_committed", "bad_behaviour")
            ),
            "permanent_off": bool((event.get("player_off") or {}).get("permanent")),
            "related": event.get("related_events") or [],
        })
    if not records:
        return pd.DataFrame()

    data = pd.DataFrame.from_records(records).sort_values("event_index", ignore_index=True)
    for column in ("player_id", "recipient_id", "replacement_id"):
        data[column] = data[column].astype("Int64")
    data["xg"] = pd.to_numeric(data["xg"], errors="coerce")
    seconds = pd.to_timedelta(data["timestamp"], errors="coerce").dt.total_seconds()
    nominal_starts = {period: sum(PERIOD_MINUTES[p] for p in range(1, period)) for period in PERIOD_MINUTES}
    fallback = (data["minute"].fillna(0) - data["period"].map(nominal_starts)) * 60 + data["second"].fillna(0)
    data["period_second"] = seconds.fillna(fallback).clip(lower=0)
    data.attrs["shootout"] = shootout if shootout_complete else {}
    return data
