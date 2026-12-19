"""Pure match statistics. Coordinates use the StatsBomb 120 × 80 pitch."""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .data import PERIOD_MINUTES

RATE_METRICS = (
    "Passes", "Completed passes", "Progressive passes", "Shots", "xG",
    "Shot assists", "Successful dribbles",
)
RADAR_SCALES = {
    "Passes": 100, "Pass completion %": 100, "Progressive passes": 20,
    "Shots": 10, "xG": 2, "Shot assists": 10, "Successful dribbles": 15,
}
PASS_RESTARTS = {"Corner", "Free Kick", "Goal Kick", "Kick Off", "Throw-in"}
ACTIVITY_TYPES = {"Passes": "Pass", "Ball receipts": "Ball Receipt*", "Carries": "Carry", "Shots": "Shot"}


@dataclass(frozen=True)
class Period:
    number: int
    start: float
    duration: float
    first_index: int
    last_index: int


@dataclass(frozen=True)
class LineupPeriod:
    start_index: int
    end_index: int
    start: float
    end: float
    players: frozenset[int]


@dataclass(frozen=True)
class Player:
    name: str
    team: str
    number: int | None = None


def add_match_clock(events: pd.DataFrame) -> tuple[pd.DataFrame, dict[int, Period]]:
    """Put period-relative timestamps on one clock including stoppage time."""
    periods = {}
    elapsed = 0.0
    data = events.copy()
    for number, group in data.groupby("period", sort=True):
        # Some feeds omit the end whistle. Use the nominal length or the last observed action.
        end = group.loc[group["type"].eq("Half End"), "period_second"]
        last = float(group["period_second"].max())
        duration = max(float(end.max()), last) if not end.empty else max(last, 60 * PERIOD_MINUTES[number])
        periods[number] = Period(number, elapsed, duration, int(group["event_index"].min()), int(group["event_index"].max()))
        elapsed += duration
    data["elapsed"] = data["period_second"] + data["period"].map({p: info.start for p, info in periods.items()})
    return data, periods


def football_clock(period: int, seconds: float) -> str:
    base = sum(PERIOD_MINUTES[p] for p in range(1, period))
    minutes, remainder = divmod(int(seconds), 60)
    nominal = PERIOD_MINUTES[period]
    if minutes >= nominal:
        return f"{base + nominal}+{minutes - nominal}:{remainder:02d}"
    return f"{base + minutes}:{remainder:02d}"


def elapsed_label(seconds: float) -> str:
    minutes, remainder = divmod(int(max(0, seconds)), 60)
    return f"{minutes}:{remainder:02d}"


def roster(events: pd.DataFrame, lineups: dict) -> tuple[dict[int, Player], dict[str, set[int]]]:
    players = {}
    starters = {}
    for group in lineups.values():
        team = group["team_name"]
        for player in group.get("lineup", []):
            player_id = player["player_id"]
            players[player_id] = Player(player["player_name"], team, player.get("jersey_number"))
            if any(pos.get("start_reason") == "Starting XI" for pos in player.get("positions") or []):
                starters.setdefault(team, set()).add(player_id)

    for row in events.itertuples(index=False):
        for player_id, name in (
            (row.player_id, row.player), (row.recipient_id, row.recipient),
            (row.replacement_id, row.replacement),
        ):
            if pd.notna(player_id) and name:
                players.setdefault(int(player_id), Player(name, row.team))
        if row.starting_xi:
            ids = set()
            for entry in row.starting_xi:
                player = entry["player"]
                ids.add(player["id"])
                players.setdefault(player["id"], Player(player["name"], row.team, entry.get("jersey_number")))
            starters[row.team] = ids
    return players, starters


def lineup_periods(events: pd.DataFrame, periods: dict[int, Period], team: str, starters: set[int]) -> list[LineupPeriod]:
    if not starters:
        return []
    active = starters.copy()
    spells = []
    first = next(iter(periods.values()))
    last = next(reversed(periods.values()))
    start_index, start = first.first_index, first.start
    changes = events.loc[
        events["team"].eq(team)
        & (events["type"].eq("Substitution") | events["dismissal"] | events["permanent_off"])
    ]
    for row in changes.itertuples(index=False):
        after = active.copy()
        if pd.notna(row.player_id):
            after.discard(int(row.player_id))
        if row.type == "Substitution" and pd.notna(row.replacement_id):
            after.add(int(row.replacement_id))
        if after == active:
            continue
        boundary = max(start, row.elapsed)
        spells.append(LineupPeriod(start_index, row.event_index + 1, start, boundary, frozenset(active)))
        start_index, start, active = row.event_index + 1, boundary, after
    spells.append(LineupPeriod(start_index, last.last_index + 1, start, last.start + last.duration, frozenset(active)))
    return spells


def player_minutes(player_id: int, spells: list[LineupPeriod], periods: dict[int, Period], period: int | None) -> float:
    if not spells:
        return np.nan
    selected = [periods[period]] if period else periods.values()
    return sum(
        max(0, min(spell.end, info.start + info.duration) - max(spell.start, info.start))
        for spell in spells if player_id in spell.players
        for info in selected
    ) / 60


def filter_events(events: pd.DataFrame, period=None, team=None, player_id=None) -> pd.DataFrame:
    selected = events
    if period is not None:
        selected = selected.loc[selected["period"].eq(period)]
    if team is not None:
        selected = selected.loc[selected["team"].eq(team)]
    if player_id is not None:
        selected = selected.loc[selected["player_id"].eq(player_id)]
    return selected


def passes(events: pd.DataFrame) -> pd.DataFrame:
    return events.loc[events["type"].eq("Pass")]


def completed(pass_events: pd.DataFrame) -> pd.Series:
    # StatsBomb ordinarily omits the outcome for completed passes.
    return pass_events["pass_outcome"].isna() | pass_events["pass_outcome"].isin(["Complete", "Success"])


def progressive(pass_events: pd.DataFrame) -> pd.Series:
    start = np.hypot(120 - pass_events["x"], 40 - pass_events["y"])
    end = np.hypot(120 - pass_events["end_x"], 40 - pass_events["end_y"])
    return completed(pass_events) & ~pass_events["pass_type"].isin(PASS_RESTARTS) & (start - end >= 10)


def passing_network(events: pd.DataFrame, spells: list[LineupPeriod], player_id=None) -> tuple[pd.DataFrame, pd.DataFrame]:
    pass_events = passes(events)
    usable = pass_events.loc[completed(pass_events)].dropna(
        subset=["player_id", "recipient_id", "x", "y", "end_x", "end_y"]
    )
    usable = usable.loc[usable["player_id"].ne(usable["recipient_id"])]
    if spells:
        mask = pd.Series(False, index=usable.index)
        for spell in spells:
            mask |= (
                usable["event_index"].ge(spell.start_index)
                & usable["event_index"].lt(spell.end_index)
                & usable["player_id"].isin(spell.players)
                & usable["recipient_id"].isin(spell.players)
            )
        usable = usable.loc[mask]
    # Use all eligible exchanges to position nodes, even when highlighting a single player's links.
    origins = usable[["player_id", "x", "y"]]
    destinations = usable[["recipient_id", "end_x", "end_y"]].set_axis(origins.columns, axis=1)
    positions = pd.concat([origins, destinations], ignore_index=True)
    nodes = positions.groupby("player_id")[["x", "y"]].mean()
    if player_id is not None:
        usable = usable.loc[usable["player_id"].eq(player_id) | usable["recipient_id"].eq(player_id)]
    # Sum both directions for a single line per connection.
    pair_ids = np.sort(usable[["player_id", "recipient_id"]].to_numpy(dtype=np.int64), axis=1)
    edges = pd.DataFrame(pair_ids, columns=["a", "b"]).value_counts().rename("passes").reset_index()
    return nodes.loc[nodes.index.isin(edges[["a", "b"]].to_numpy().ravel())], edges


def shots(events: pd.DataFrame) -> pd.DataFrame:
    return events.loc[events["type"].eq("Shot")]


def player_stats(events: pd.DataFrame, minutes: float) -> dict[str, float]:
    pass_events = passes(events)
    shot_events = shots(events)
    complete = int(completed(pass_events).sum())
    return {
        "Minutes": minutes,
        "Passes": len(pass_events),
        "Completed passes": complete,
        "Pass completion %": 100 * complete / len(pass_events) if len(pass_events) else np.nan,
        "Progressive passes": int(progressive(pass_events).sum()),
        "Shots": len(shot_events),
        "xG": total_xg(shot_events),
        "Shot assists": int(pass_events["shot_assist"].sum()),
        "Successful dribbles": int(events["dribble_outcome"].eq("Complete").sum()),
    }


def per_90(stats: dict[str, float]) -> dict[str, float]:
    minutes = stats["Minutes"]
    factor = 90 / minutes if minutes > 0 else np.nan
    return {
        metric: value * factor if metric in RATE_METRICS else value
        for metric, value in stats.items()
    }


def total_xg(shot_events: pd.DataFrame) -> float:
    if shot_events["xg"].isna().any():
        return np.nan
    return float(shot_events["xg"].sum())


def final_third_entries(pass_events: pd.DataFrame) -> pd.DataFrame:
    enters = pass_events["x"].lt(80) & pass_events["end_x"].ge(80)
    return pass_events.loc[completed(pass_events) & enters]


def entry_zones(pass_events: pd.DataFrame) -> pd.Series:
    final_third = final_third_entries(pass_events)["end_y"].dropna()
    wide_left = final_third.lt(80 / 3)
    wide_right = final_third.ge(160 / 3)
    return pd.Series({"Left": wide_left.sum(), "Centre": (~wide_left & ~wide_right).sum(), "Right": wide_right.sum()})


def team_stats(events: pd.DataFrame) -> dict[str, float]:
    metrics = player_stats(events, np.nan)
    pass_events = passes(events)
    shot_outcomes = shots(events)["shot_outcome"]
    return {
        **{key: value for key, value in metrics.items() if key != "Minutes"},
        "Shot goals": int(shot_outcomes.eq("Goal").sum()),
        "Shots on target": int(shot_outcomes.isin(["Goal", "Saved", "Saved To Post"]).sum()),
        "Final-third pass entries": len(final_third_entries(pass_events)),
    }


def scoring_events(events: pd.DataFrame, teams: tuple[str, str]) -> pd.DataFrame:
    goals = events.loc[events["shot_outcome"].eq("Goal") | events["type"].eq("Own Goal For")]
    against = events.loc[events["type"].eq("Own Goal Against")].copy()
    own_for = goals.loc[goals["type"].eq("Own Goal For")]
    # Older files may only record Own Goal Against. Prefer the credited side's record if both exist.
    used = set()
    include = []
    for row in against.itertuples():
        candidates = own_for.loc[own_for["team"].ne(row.team) & own_for["period"].eq(row.period)]
        candidates = candidates.loc[~candidates.index.isin(used)]
        linked = candidates.loc[
            candidates["id"].isin(row.related) | candidates["related"].map(lambda related, event_id=row.id: event_id in related)
        ]
        if linked.empty:
            linked = candidates.loc[candidates["period_second"].sub(row.period_second).abs().le(2)]
        if linked.empty:
            include.append(row.Index)
        else:
            used.add(linked.index[0])
    against = against.loc[include]
    against["team"] = against["team"].map({teams[0]: teams[1], teams[1]: teams[0]})
    return pd.concat([goals, against]).sort_values("event_index")
