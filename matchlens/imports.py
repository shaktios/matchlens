"""Validate private single-match uploads and adapt them to the existing event schema."""

import csv
import io
import json
import math
import re
from dataclasses import dataclass
from itertools import islice

import pandas as pd

from .data import normalize_events

EVENT_TYPES = {
    "Pass", "Ball Receipt*", "Carry", "Shot", "Dribble", "Starting XI", "Half Start", "Half End",
    "Substitution", "Player Off", "Own Goal Against", "Own Goal For", "Bad Behaviour", "Foul Committed",
}
PASS_OUTCOMES = {"Complete", "Success", "Incomplete", "Out", "Pass Offside", "Injury Clearance", "Unknown"}
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_EVENTS = 20_000
NATIVE_CLOCK = re.compile(r"\d{2}:[0-5]\d:[0-5]\d(?:\.\d{1,9})?")


class ImportError(ValueError):
    """An event file failed validation."""


@dataclass
class ImportedMatch:
    events: pd.DataFrame
    teams: tuple[str, str]
    metadata: dict


def _number(row, key, *, low=0, high=math.inf, integer=False):
    value = row.get(key)
    if value in (None, ""):
        return None
    if isinstance(value, bool):
        raise TypeError(key)
    number = float(value)
    if not math.isfinite(number) or not low <= number <= high or (integer and not number.is_integer()):
        raise ValueError(key)
    return int(number) if integer else number


def _point(row, x, y):
    value = [_number(row, x, high=120), _number(row, y, high=80)]
    if value.count(None) == 1:
        raise ValueError(x)
    return None if value[0] is None else value


def _person(row, id_key, name_key):
    player_id = _number(row, id_key, integer=True, low=1)
    name = row.get(name_key)
    if player_id is None and not name:
        return None
    if player_id is None or not isinstance(name, str) or not name.strip():
        raise ValueError(id_key)
    return {"id": player_id, "name": name.strip()}


def _flat_event(row, index):
    team, kind = row.get("team"), row.get("type")
    period = _number(row, "period", low=1, high=5, integer=True)
    second = _number(row, "period_second", high=7200)
    if not isinstance(team, str) or not team.strip() or kind not in EVENT_TYPES or period is None or second is None:
        raise ValueError("required columns")
    whole_minutes, seconds = divmod(second, 60)
    hours, minutes = divmod(int(whole_minutes), 60)
    event = {
        "index": _number(row, "event_index", low=1, integer=True) or index,
        "type": {"name": kind}, "team": {"name": team.strip()}, "period": period,
        "timestamp": f"{hours:02}:{minutes:02}:{seconds:012.9f}",
        "player": _person(row, "player_id", "player"),
        "location": _point(row, "x", "y"),
    }
    for key in ("outcome", "pass_type", "shot_type"):
        if row.get(key) is not None and not isinstance(row[key], str):
            raise ValueError(key)
    outcome = row.get("outcome") or None
    if kind == "Pass":
        if outcome is not None and outcome not in PASS_OUTCOMES:
            raise ValueError("outcome")
        assist = row.get("shot_assist")
        if assist not in (None, "", True, False, "true", "false", "1", "0"):
            raise ValueError("shot_assist")
        event["pass"] = {
            "recipient": _person(row, "recipient_id", "recipient"),
            "end_location": _point(row, "end_x", "end_y"),
            "outcome": {"name": outcome or "Unrecorded"},
            "type": {"name": row.get("pass_type") or None},
            "shot_assist": assist in (True, "1", "true"),
        }
    elif kind == "Shot":
        event["shot"] = {
            "outcome": {"name": outcome} if outcome else None,
            "statsbomb_xg": _number(row, "xg", high=1),
            "type": {"name": row.get("shot_type") or None},
        }
    elif kind == "Dribble":
        event["dribble"] = {"outcome": {"name": outcome} if outcome else None}
    elif kind == "Substitution":
        replacement = _person(row, "replacement_id", "replacement")
        if event["player"] is None or replacement is None:
            raise ValueError("substitution")
        event["substitution"] = {"replacement": replacement}
    return event


def _upload_rows(content, file_name):
    if len(content) > MAX_UPLOAD_BYTES:
        raise ImportError("Choose a file that’s 20 MB or smaller.")
    try:
        text = content.decode("utf-8-sig")
        if file_name.lower().endswith(".csv"):
            table = csv.DictReader(io.StringIO(text), strict=True)
            if not {"team", "type", "period", "period_second"} <= set(table.fieldnames or []):
                raise ImportError("CSV requires team, type, period and period_second columns.")
            if len(table.fieldnames) != len(set(table.fieldnames)):
                raise ImportError("Give each CSV column a different name.")
            return list(islice(table, MAX_EVENTS + 1)), {}
        if file_name.lower().endswith(".json"):
            document = json.loads(text)
            if isinstance(document, list):
                return document, {}
            if isinstance(document, dict) and isinstance(document.get("events"), list):
                metadata = document.get("match") or {}
                if isinstance(metadata, dict):
                    return document["events"], metadata
    except (UnicodeDecodeError, csv.Error, json.JSONDecodeError) as exc:
        raise ImportError("Save the file as a UTF-8 CSV or JSON file and try again.") from exc
    raise ImportError("Upload a CSV or JSON file. For JSON, use a list of events or put the list under `events`.")


def _native_event(row):
    for field in ("type", "team"):
        name = row[field]["name"]
        if not isinstance(name, str) or not name.strip():
            raise ValueError(field)
    if type(row["period"]) is not int or row["period"] not in range(1, 6):
        raise ValueError("period")
    if not NATIVE_CLOCK.fullmatch(row["timestamp"]):
        raise ValueError("timestamp")
    if type(row["index"]) is not int or row["index"] <= 0:
        raise ValueError("index")

    actor = row.get("player")
    recipient = (row.get("pass") or {}).get("recipient")
    replacement = (row.get("substitution") or {}).get("replacement")
    if row["type"]["name"] == "Substitution" and not (actor and replacement):
        raise ValueError("substitution")
    lineup = (row.get("tactics") or {}).get("lineup", [])
    people = [person for person in (actor, recipient, replacement) if person is not None]
    people.extend(entry["player"] for entry in lineup)
    for player in people:
        if (
            type(player["id"]) is not int or player["id"] <= 0
            or not isinstance(player["name"], str) or not player["name"].strip()
        ):
            raise ValueError("player")
    for field in ("pass", "shot", "dribble"):
        details = row.get(field) or {}
        for key in ("outcome", "type"):
            if details.get(key) is not None and not isinstance(details[key]["name"], str):
                raise ValueError(key)
    if row["type"]["name"] == "Pass" and not row.get("pass"):
        raise ValueError("pass")
    _number(row.get("shot") or {}, "statsbomb_xg", high=1)
    return row


def _add_starting_lineups(raw):
    for team in {event["team"]["name"] for event in raw}:
        starters = [event for event in raw if event["team"]["name"] == team and event["type"]["name"] == "Starting XI"]
        if not starters:
            continue
        players = [event["player"] for event in starters if event["player"] is not None]
        if len(starters) != 11 or len({player["id"] for player in players}) != 11 or any(event["period"] != 1 for event in starters):
            raise ImportError("List 11 different starters for each team in the first half.")
        starters[0]["tactics"] = {"lineup": [{"player": player} for player in players]}


def _validate_match(normalized, metadata):
    teams = tuple(normalized["team"].dropna().unique())
    if len(teams) != 2 or any(not isinstance(team, str) or not team.strip() for team in teams):
        raise ImportError("Include events from one match with exactly two teams.")
    if metadata.get("home_team") is not None or metadata.get("away_team") is not None:
        official = (metadata.get("home_team"), metadata.get("away_team"))
        if official not in (teams, teams[::-1]):
            raise ImportError("Use the same team names in the match details and the events.")
        teams = official
    if metadata.get("home_team") is None and any(metadata.get(k) is not None for k in ("home_score", "away_score")):
        raise ImportError("Include the home and away team names with the score.")
    for field in ("home_score", "away_score"):
        score = metadata.get(field)
        if score is not None and (type(score) is not int or score < 0):
            raise ImportError("Use whole numbers of zero or more for the score.")
    date = metadata.get("match_date")
    if date is not None and (not isinstance(date, str) or pd.isna(pd.to_datetime(date, errors="coerce"))):
        raise ImportError("Check the match date. Use YYYY-MM-DD.")
    ids = ["player_id", "recipient_id", "replacement_id"]
    people = normalized.melt(id_vars="team", value_vars=ids)
    if people.groupby("value")["team"].nunique().gt(1).any():
        raise ImportError("Player IDs can’t be shared across teams. Give each player a unique ID.")
    return teams


def load_upload(content: bytes, file_name: str) -> ImportedMatch:
    rows, metadata = _upload_rows(content, file_name)
    if not rows:
        raise ImportError("There are no events in this file.")
    if len(rows) > MAX_EVENTS:
        raise ImportError(f"Upload up to {MAX_EVENTS:,} events from one match.")
    raw = []
    native = isinstance(rows[0], dict) and isinstance(rows[0].get("type"), dict)
    for index, row in enumerate(rows, start=1):
        try:
            if not isinstance(row, dict) or None in row:
                raise ValueError("malformed row")
            event = _native_event(row) if native else _flat_event(row, index)
            raw.append(event)
        except (AttributeError, KeyError, OverflowError, TypeError, ValueError) as exc:
            raise ImportError(f"Invalid event values in row {index}. Check the fields against the format in the README.") from exc
    if len({event["index"] for event in raw}) != len(raw):
        raise ImportError("Give each event a different index.")
    if not native:
        _add_starting_lineups(raw)
    try:
        normalized = normalize_events(raw)
    except (AttributeError, KeyError, OverflowError, TypeError, ValueError) as exc:
        raise ImportError("Some event details are unreadable. Check the file format in the README.") from exc
    if normalized.empty:
        raise ImportError("Include events from normal time or extra time.")
    teams = _validate_match(normalized, metadata)
    normalized.attrs["flat"] = not native
    if not native:
        pass_rows = [row for row in rows if row.get("type") == "Pass"]
        assist_recorded = bool(pass_rows) and all(row.get("shot_assist") not in (None, "") for row in pass_rows)
    else:
        assist_recorded = any(
            any(field in (row.get("pass") or {}) for field in ("shot_assist", "goal_assist", "assisted_shot_id"))
            for row in rows
        )
    normalized.attrs["imported"] = True
    normalized.attrs["shot_assists_recorded"] = assist_recorded
    return ImportedMatch(normalized, teams, metadata)
