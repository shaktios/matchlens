"""Validate private single-match uploads and adapt them to the existing event schema."""

import csv
import io
import json
import math
import re
from dataclasses import dataclass

import pandas as pd

from .data import normalize_events

EVENT_TYPES = {
    "Pass", "Ball Receipt*", "Carry", "Shot", "Dribble", "Starting XI", "Half Start", "Half End",
    "Substitution", "Player Off", "Own Goal Against", "Own Goal For", "Bad Behaviour", "Foul Committed",
}
PASS_OUTCOMES = {"Complete", "Success", "Incomplete", "Out", "Pass Offside", "Injury Clearance", "Unknown"}
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
NATIVE_CLOCK = re.compile(r"\d{2}:[0-5]\d:[0-5]\d(?:\.\d{1,9})?")


class ImportError(ValueError):
    """An upload validation error with a localizable message and optional row."""

    def __init__(self, message, row=None):
        super().__init__(message)
        self.row = row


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
        raise ValueError(key)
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
            "outcome": {"name": outcome or "Unknown"},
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
        raise ImportError("The file exceeds the 20 MB upload limit.")
    try:
        text = content.decode("utf-8-sig")
        if file_name.lower().endswith(".csv"):
            table = csv.DictReader(io.StringIO(text), strict=True)
            if not {"team", "type", "period", "period_second"} <= set(table.fieldnames or []):
                raise ImportError("CSV requires team, type, period and period_second columns.")
            return list(table), {}
        if file_name.lower().endswith(".json"):
            document = json.loads(text)
            if isinstance(document, list):
                return document, {}
            if isinstance(document, dict) and isinstance(document.get("events"), list):
                metadata = document.get("match") or {}
                if isinstance(metadata, dict):
                    return document["events"], metadata
    except (UnicodeDecodeError, csv.Error, json.JSONDecodeError) as exc:
        raise ImportError("The file could not be read as UTF-8 CSV or JSON.") from exc
    raise ImportError("Use an event CSV, a JSON event array or a JSON object with an events array.")


def load_upload(content: bytes, file_name: str) -> ImportedMatch:
    rows, metadata = _upload_rows(content, file_name)
    if not rows:
        raise ImportError("The file contains no events.")
    raw = []
    native = isinstance(rows[0], dict) and isinstance(rows[0].get("type"), dict)
    for index, row in enumerate(rows, start=1):
        try:
            if not isinstance(row, dict) or None in row:
                raise ValueError("malformed row")
            if native:
                if not isinstance(row["type"]["name"], str) or not isinstance(row["team"]["name"], str):
                    raise ValueError("event identity")
                clock = row.get("timestamp")
                if (
                    type(row["period"]) is not int or row["period"] not in range(1, 6)
                    or not isinstance(clock, str) or not NATIVE_CLOCK.fullmatch(clock)
                ):
                    raise ValueError("event clock")
                if type(row["index"]) is not int or row["index"] <= 0:
                    raise ValueError("event index")
                if row["type"]["name"] == "Starting XI":
                    for entry in (row.get("tactics") or {}).get("lineup", []):
                        player = entry["player"]
                        if type(player["id"]) is not int or not isinstance(player["name"], str):
                            raise ValueError("starting player")
                raw.append(row)
            else:
                raw.append(_flat_event(row, index))
        except (AttributeError, KeyError, OverflowError, TypeError, ValueError) as exc:
            raise ImportError("Invalid event values at row {row}. Check the input schema.", row=index) from exc
    if len({event["index"] for event in raw}) != len(raw):
        raise ImportError("Event indices must be unique within a match.")
    if not native:
        for team in {event["team"]["name"] for event in raw}:
            starters = [event for event in raw if event["team"]["name"] == team and event["type"]["name"] == "Starting XI"]
            if not starters:
                continue
            players = [event["player"] for event in starters if event["player"] is not None]
            if len(starters) != 11 or len({player["id"] for player in players}) != 11 or any(event["period"] != 1 for event in starters):
                raise ImportError("CSV starting lineups require 11 distinct players per team in period 1.")
            starters[0]["tactics"] = {"lineup": [{"player": player} for player in players]}
    try:
        normalized = normalize_events(raw)
    except (AttributeError, KeyError, OverflowError, TypeError, ValueError) as exc:
        raise ImportError("Invalid nested event fields. Check the input schema.") from exc
    if normalized.empty:
        raise ImportError("No events from regulation or extra time were found.")
    teams = tuple(normalized["team"].dropna().unique())
    if len(teams) != 2 or any(not isinstance(team, str) or not team.strip() for team in teams):
        raise ImportError("The file must contain events for exactly two teams in one match.")
    if all(metadata.get(field) is not None for field in ("home_team", "away_team")):
        official = (metadata["home_team"], metadata["away_team"])
        if official not in (teams, teams[::-1]):
            raise ImportError("The match teams do not match the event teams.")
        teams = official
    for field in ("home_score", "away_score"):
        score = metadata.get(field)
        if score is not None and (type(score) is not int or score < 0):
            raise ImportError("Match scores must be non-negative integers.")
    date = metadata.get("match_date")
    if date is not None and (not isinstance(date, str) or pd.isna(pd.to_datetime(date, errors="coerce"))):
        raise ImportError("The match date is invalid.")
    normalized["xg"] = normalized["xg"].where(normalized["xg"].between(0, 1))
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
