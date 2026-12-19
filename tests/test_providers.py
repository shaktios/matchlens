import csv
import gzip
import io
import json
from datetime import time
from pathlib import Path

import pandas as pd
import pytest

from matchlens import analysis as stats
from matchlens import data, imports, providers
from matchlens.imports import ImportError, load_upload

FIXTURES = Path(__file__).parent / "fixtures"


def period_seconds(event):
    clock = time.fromisoformat(event["timestamp"])
    return clock.hour * 3600 + clock.minute * 60 + clock.second + clock.microsecond / 1_000_000


def test_norwegian_coverage_distinguishes_unavailable_competitions():
    catalog = providers.OpenFootballProvider().competitions()
    assert set(catalog["competition_id"]) == set(providers.NORWEGIAN_COMPETITIONS)
    assert catalog.loc[catalog["competition_id"].eq("no1"), "season_id"].tolist() == [2023, 2024, 2025]
    unavailable = catalog.loc[catalog["season_id"].isna(), "competition_id"]
    assert set(unavailable) == {"no3", "no4", "regional", "now1", "now2", "nowcup"}
    assert not isinstance(providers.OpenFootballProvider(), providers.EventProvider)
    assert isinstance(providers.StatsBombProvider(), providers.EventProvider)
    assert providers.norwegian_matches("now1", 2025).empty


def test_openfootball_parses_real_scores_shootouts_and_missing_scores():
    payload = json.loads((FIXTURES / "openfootball-nm-2025-excerpt.json").read_text())
    rows = providers.openfootball_matches(payload).set_index("home_team")
    assert rows.loc["Innstrandens IL", "away_score"] == 8
    assert rows.loc["Nordstrand IF", "home_score"] == 3
    assert rows.loc["Nordstrand IF", "penalties"] == [2, 4]
    assert rows["home_score"].isna().sum() == 1
    assert providers.openfootball_matches({"matches": []}).empty
    with pytest.raises(data.DataUnavailable):
        providers.openfootball_matches({"message": "unavailable"})


def test_norwegian_provider_fetches_supported_season(monkeypatch):
    fixture = FIXTURES / "openfootball-nm-2025-excerpt.json"
    requested = []

    def read_fixture(url, *, timeout):
        requested.append(url)
        assert timeout > 0
        return fixture.open("rb")

    providers.norwegian_matches.clear()
    monkeypatch.setattr(providers, "urlopen", read_fixture)
    provider = providers.OpenFootballProvider()
    season = provider.competitions().loc[lambda c: c["competition_id"].eq("nocup"), "season_id"].iloc[0]
    try:
        assert len(provider.matches("nocup", season)) == 3
        assert len(provider.matches("nocup", season)) == 3
        assert requested == [f"{providers.OPENFOOTBALL_BASE}/norway_2025_nocup.json"]
    finally:
        providers.norwegian_matches.clear()


@pytest.fixture(scope="module")
def real_events():
    with gzip.open(FIXTURES / "statsbomb-3869685.json.gz", "rt") as file:
        return json.load(file)


def test_native_json_matches_public_event_normalization(real_events):
    raw = {"events": real_events, "match": {
        "match_date": "2022-12-18", "home_team": "Argentina", "away_team": "France",
        "home_score": 3, "away_score": 3,
    }}
    imported = load_upload(json.dumps(raw).encode(), "game.json")
    actual = imported.events.copy()
    expected = data.normalize_events(real_events)
    pd.testing.assert_frame_equal(actual, expected)
    assert imported.teams == ("Argentina", "France")
    assert imported.events.attrs["imported"] is True
    assert {"xg", "network", "shot_outcomes", "shot_assists"} <= providers.event_capabilities(actual)


def test_native_json_retains_pass_metrics_with_explicit_unknown_outcomes(real_events):
    imported = load_upload(json.dumps(real_events).encode(), "match.json")
    assert stats.passes(imported.events)["pass_outcome"].eq("Unknown").any()
    assert {"pass_outcomes", "progressive"} <= providers.event_capabilities(imported.events)


def test_missing_shootout_outcome_hides_result(real_events):
    attempts = [event for event in real_events if event["period"] == 5 and event["type"]["name"] == "Shot"]
    incomplete = dict(attempts[0], shot={})
    events = data.normalize_events([real_events[0], incomplete, *attempts[1:]])
    assert events.attrs["shootout"] == {}


def test_upload_rejects_conflicting_player_ids(real_events):
    shots = [event for event in real_events if event["type"]["name"] == "Shot" and event["period"] < 5]
    rows = [{
        "team": event["team"]["name"], "period": event["period"], "type": "Shot",
        "period_second": period_seconds(event), "player": event["player"]["name"], "player_id": 1,
    } for event in shots]
    with pytest.raises(ImportError, match="Player IDs"):
        load_upload(json.dumps(rows).encode(), "shots.json")


def test_csv_missing_coordinates_and_xg_do_not_unlock_advanced_charts(real_events):
    shots = [event for event in real_events if event["type"]["name"] == "Shot" and event["period"] < 5]
    file = io.StringIO()
    writer = csv.writer(file)
    writer.writerow(["team", "type", "period", "period_second", "player_id", "player", "outcome"])
    for event in shots:
        writer.writerow([
            event["team"]["name"], "Shot", event["period"], period_seconds(event),
            event["player"]["id"], event["player"]["name"], event["shot"]["outcome"]["name"],
        ])
    imported = load_upload(file.getvalue().encode(), "shots.csv")
    assert len(imported.events) == 30
    assert imported.events[["x", "y", "xg"]].isna().all(axis=None)
    assert providers.event_capabilities(imported.events) == {"shots", "shot_outcomes", "players"}
    assert pd.isna(stats.total_xg(imported.events))


def test_flat_pass_completion_requires_explicit_outcome(real_events):
    one_per_team = {}
    for event in real_events:
        if event["type"]["name"] == "Pass" and "outcome" not in event["pass"] and event["pass"].get("recipient"):
            one_per_team.setdefault(event["team"]["name"], event)
    rows = [{
        "team": event["team"]["name"], "type": "Pass", "period": event["period"],
        "period_second": period_seconds(event),
        "player_id": event["player"]["id"], "player": event["player"]["name"],
        "recipient_id": event["pass"]["recipient"]["id"], "recipient": event["pass"]["recipient"]["name"],
        "x": event["location"][0], "y": event["location"][1],
        "end_x": event["pass"]["end_location"][0], "end_y": event["pass"]["end_location"][1],
    } for event in one_per_team.values()]
    imported = load_upload(json.dumps(rows).encode(), "passes.json")
    assert "network" not in providers.event_capabilities(imported.events)
    assert not stats.completed(imported.events).any()
    for row in rows:
        row["outcome"] = "Complete"
    imported = load_upload(json.dumps(rows).encode(), "passes.json")
    assert "network" in providers.event_capabilities(imported.events)


@pytest.mark.parametrize(("content", "filename", "message"), [
    (b"team,type,period\n", "bad.csv", "CSV requires"),
    (b"[]", "empty.json", "no events"),
    (b'{"events": [{ "team": "A", "period": 1, "type": "Shot", "period_second": 12, "x": 121 }]}',
     "bad.json", "Invalid event values"),
    (b'{"events": [{ "team": "A", "period": 1, "type": "Shot", "period_second": 12 }]}',
     "bad.json", "exactly two teams"),
])
def test_invalid_uploads_return_actionable_messages(content, filename, message):
    with pytest.raises(ImportError, match=message):
        load_upload(content, filename)


@pytest.mark.parametrize(("filename", "content"), [
    ("events.csv", b"team,type,period,period_second\nA,Carry,1,1\nB,Carry,1,2\n"),
    (
        "events.json",
        (
            b'[{"team":"A","type":"Carry","period":1,"period_second":1},'
            b'{"team":"B","type":"Carry","period":1,"period_second":2}]'
        ),
    ),
])
def test_upload_rejects_too_many_events(monkeypatch, filename, content):
    monkeypatch.setattr(imports, "MAX_EVENTS", 1)
    with pytest.raises(ImportError, match="Upload up to"):
        load_upload(content, filename)
