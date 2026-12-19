import gzip
import json
from pathlib import Path

import pandas as pd
import pytest

from matchlens import analysis as a
from matchlens.charts import activity_grid, xg_timeline
from matchlens.data import normalize_events

TEAMS = ("Argentina", "France")
MESSI = 5503
DI_MARIA = 2995
ACUNA = 19597


@pytest.fixture(scope="module")
def match():
    path = Path(__file__).parent / "fixtures" / "statsbomb-3869685.json.gz"
    with gzip.open(path, "rt") as file:
        raw = json.load(file)
    return a.add_match_clock(normalize_events(raw))


def test_periods_preserve_stoppage_and_exclude_shootout(match):
    events, periods = match
    assert len(events) == 4386
    assert list(periods) == [1, 2, 3, 4]
    assert events.attrs["shootout"] == {"Argentina": 4, "France": 2}
    assert periods[2].start == pytest.approx(3154.569)
    assert periods[4].start == pytest.approx(7337.138)
    for previous, current in zip(periods.values(), list(periods.values())[1:]):
        assert current.start == pytest.approx(previous.start + previous.duration)
    assert a.football_clock(1, 3154.569) == "45+7:34"


def test_world_cup_final_team_totals(match):
    events, _ = match
    argentina = a.team_stats(a.filter_events(events, team="Argentina"))
    france = a.team_stats(a.filter_events(events, team="France"))
    assert argentina["Passes"] == 693
    assert argentina["Completed passes"] == 560
    assert argentina["Pass completion %"] == pytest.approx(100 * 560 / 693)
    assert argentina["Progressive passes"] == 115
    assert argentina["Final-third pass entries"] == 36
    assert argentina["Shot assists"] == 15
    assert argentina["Successful dribbles"] == 9
    assert (argentina["Shots"], france["Shots"]) == (20, 10)
    assert argentina["xG"] == pytest.approx(2.758305926)
    assert france["xG"] == pytest.approx(2.272617949)


def test_substitution_minutes_and_networks(match):
    events, periods = match
    players, starters = a.roster(events, {})
    argentina = a.filter_events(events, team="Argentina")
    assert players[DI_MARIA].name == "Ángel Fabián Di María Hernández"
    spells = a.lineup_periods(events, periods, "Argentina", starters["Argentina"])
    assert a.player_minutes(MESSI, spells, periods, 2) == pytest.approx(53 + 37.921 / 60)
    assert a.player_minutes(DI_MARIA, spells, periods, 2) == pytest.approx(18 + 51.930 / 60)
    assert a.player_minutes(ACUNA, spells, periods, 1) == 0
    assert a.player_minutes(ACUNA, spells, periods, 2) == pytest.approx((3217.921 - 1131.930) / 60)
    first, edges_first = a.passing_network(argentina, spells[:1])
    second, edges_second = a.passing_network(argentina, spells[1:2])
    assert DI_MARIA in first.index and ACUNA not in first.index
    assert ACUNA in second.index and DI_MARIA not in second.index
    assert not edges_first.empty and not edges_second.empty
    _, focused = a.passing_network(argentina, spells, MESSI)
    assert (focused["a"].eq(MESSI) | focused["b"].eq(MESSI)).all()
    assert not focused.empty


def test_per_90_and_absent_metrics(match):
    events, periods = match
    messi = a.filter_events(events, player_id=MESSI)
    _, starters = a.roster(events, {})
    spells = a.lineup_periods(events, periods, "Argentina", starters["Argentina"])
    minutes = a.player_minutes(MESSI, spells, periods, None)
    totals = a.player_stats(messi, minutes)
    rates = a.per_90(totals)
    assert rates["Passes"] == pytest.approx(totals["Passes"] * 90 / minutes)
    assert rates["Pass completion %"] == totals["Pass completion %"]
    assert pd.isna(a.per_90(a.player_stats(messi.iloc[:0], 0))["Shots"])
    assert pd.isna(a.player_minutes(MESSI, [], periods, None))
    assert pd.isna(a.total_xg(a.shots(messi).assign(xg=float("nan"))))


def test_incomplete_xg_is_not_a_match_total(match):
    events, _ = match
    shots = a.shots(events).copy()
    shots.loc[shots.index[0], "xg"] = float("nan")
    assert pd.isna(a.total_xg(shots))
    assert a.total_xg(shots.iloc[:0]) == 0


def test_entry_zones_match_team_totals_in_each_period(match):
    events, periods = match
    for period in periods:
        for team in TEAMS:
            selected = a.filter_events(events, period, team)
            zones = a.entry_zones(a.passes(selected))
            assert zones.sum() == a.team_stats(selected)["Final-third pass entries"]


def test_goal_markers_and_xg_follow_event_order(match):
    events, periods = match
    goals = a.scoring_events(events, TEAMS)
    assert goals["minute"].tolist() == [22, 35, 79, 80, 107, 117]
    fig = xg_timeline(events, periods, TEAMS)
    for team, color in zip(TEAMS, ("#17675e", "#a34f37")):
        curve = next(trace for trace in fig.data if trace.name == team)
        markers = next(trace for trace in fig.data if trace.name == f"{team} goal")
        assert curve.y[-1] == pytest.approx(a.total_xg(a.shots(a.filter_events(events, team=team))))
        assert list(curve.x) == sorted(curve.x)
        assert markers.marker.color == color
        assert list(markers.x) == pytest.approx(goals.loc[goals["team"].eq(team), "elapsed"] / 60)
    assert len(fig.layout.shapes) == 3
    half = xg_timeline(events, periods, TEAMS, 2)
    assert len(half.data) == 3
    assert half.data[0].y[0] == 0
    assert len(half.layout.shapes) == 0


@pytest.mark.parametrize("event_type", a.ACTIVITY_TYPES.values())
def test_heatmap_bins_preserve_located_event_counts(match, event_type):
    events, _ = match
    selected = events.loc[events["type"].eq(event_type)]
    grid = activity_grid(selected)
    assert grid["statistic"].shape == (8, 12)
    assert grid["statistic"].sum() == len(selected.dropna(subset=["x", "y"]))
