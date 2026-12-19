"""Streamlit match selection, filters, and analysis views."""

from dataclasses import dataclass, replace
from hashlib import sha256
from threading import Lock

import pandas as pd
import streamlit as st

from . import analysis as stats
from . import charts, data, providers
from .appearance import active_scheme
from .formatting import date, number
from .imports import ImportError as EventImportError
from .imports import load_upload

# StatsBomb IDs for Spain v Costa Rica, 23 November 2022.
WORLD_CUP = 43
WORLD_CUP_2022 = 106
SPAIN_COSTA_RICA = 3857291

OVERVIEW_METRICS = ("xG", "Shots", "Shots on target", "Passes", "Pass completion %", "Final-third pass entries")
APP_RUN_LOCK = Lock()


@dataclass
class MatchView:
    match_id: int | str
    teams: tuple[str, str]
    events: pd.DataFrame
    periods: dict[int, stats.Period]
    players: dict[int, stats.Player]
    lineups: dict[str, list[stats.LineupPeriod]]
    selected_period: int | None
    team: str | None
    player: int | None
    capabilities: set[str]

    @property
    def visible_teams(self):
        return (self.team,) if self.team else self.teams

    @property
    def colors(self):
        return dict(zip(self.teams, charts.palette.get().teams))

    def player_label(self, player_id):
        player = self.players[player_id]
        return f"{player.name} · {player.team}"

    def team_events(self, team, player=None):
        return stats.filter_events(self.events, self.selected_period, team, player)


def select_option(label, options, *, key, format_func=str, default=None):
    # Keep a selection across reruns only while it is still available.
    state_key = f"selection_{key}"
    previous = st.session_state.get(state_key)
    if previous not in options:
        previous = default if default in options else options[0]
    index = options.index(previous)
    selected = st.selectbox(label, options, index=index, format_func=format_func, key=key)
    if selected not in options:
        selected = options[index]
    st.session_state[state_key] = selected
    return selected


def fetch(fetcher, *args):
    try:
        with st.spinner("Loading match data…"):
            return fetcher(*args)
    except data.DataUnavailable as exc:
        st.warning(str(exc))
        st.button("Try again", type="primary")
        st.stop()


def score_text(match):
    if pd.isna(match.get("home_score")) or pd.isna(match.get("away_score")):
        return "–"
    return f"{int(match['home_score'])}–{int(match['away_score'])}"


def select_match(provider, source_id):
    catalog = fetch(provider.competitions)
    if catalog.empty:
        st.info("No competitions are available.")
        st.stop()
    with st.sidebar:
        available = catalog.drop_duplicates("competition_id").set_index("competition_id")
        labels = {}
        for competition_id, row in available.iterrows():
            gender = str(row.get("competition_gender", "")).lower()
            division = {"female": "Women", "male": "Men"}.get(gender)
            parts = [row.get("country_name"), row["competition_name"], division]
            labels[competition_id] = " · ".join(str(part) for part in parts if pd.notna(part) and part)
        competitions = sorted(labels, key=labels.get)
        competition = select_option(
            "Competition", competitions, format_func=labels.get,
            default=WORLD_CUP, key=f"competition_{source_id}",
        )
        seasons = catalog.loc[catalog["competition_id"].eq(competition)].dropna(subset=["season_id"]).drop_duplicates("season_id")
        seasons = seasons.sort_values("season_name", ascending=False).set_index("season_id")
        if seasons.empty:
            st.info("No seasons found. Try another competition.")
            st.stop()
        season = select_option(
            "Season", seasons.index.tolist(), format_func=seasons["season_name"].get,
            default=WORLD_CUP_2022 if competition == WORLD_CUP else None,
            key=f"season_{competition}",
        )
    schedule = fetch(provider.matches, competition, season)
    if schedule.empty:
        st.info("No matches found. Try another season or competition.")
        st.stop()
    with st.sidebar:
        team_names = pd.concat([schedule["home_team"], schedule["away_team"]]).dropna()
        teams = sorted(team_names.unique(), key=str.casefold)
        team = select_option(
            "Filter matches by team", ["", *teams],
            format_func=lambda team: team or "All teams",
            key=f"schedule_team_{source_id}_{competition}_{season}",
        )
        if team:
            schedule = schedule.loc[schedule["home_team"].eq(team) | schedule["away_team"].eq(team)]
        schedule = schedule.set_index("match_id")
        labels = {
            match_id: f"{date(row['match_date'])} · {row['home_team']} {score_text(row)} {row['away_team']}"
            for match_id, row in schedule.iterrows()
        }
        match_id = select_option(
            "Match", schedule.index.tolist(), format_func=labels.get,
            default=SPAIN_COSTA_RICA, key=f"match_{source_id}_{competition}_{season}",
        )
    competition_name = available.loc[competition, "competition_name"]
    return match_id, schedule.loc[match_id], competition_name, seasons.loc[season, "season_name"], schedule


def show_header(match, competition, season, penalties=None):
    home, away = match["home_team"], match["away_team"]
    st.title(f"{home}  {score_text(match)}  {away}", anchor=False)
    details = [value for value in (competition, season) if value]
    if match.get("match_date"):
        details.append(date(match["match_date"]))
    if penalties:
        details.append(f"Penalty shootout {penalties[0]}–{penalties[1]}")
    st.write(" · ".join(details))


def prepare_view(match_id, match, events, lineup_data):
    events, periods = stats.add_match_clock(events)
    teams = (match["home_team"], match["away_team"])
    players, starters = stats.roster(events, lineup_data)
    if events.attrs.get("imported"):
        timed_periods = set(events.loc[events["type"].eq("Half End"), "period"])
        if not set(periods) <= timed_periods:
            starters = {}
        starters = {team: players for team, players in starters.items() if len(players) == 11}
    lineups = {team: stats.lineup_periods(events, periods, team, starters.get(team, set())) for team in teams}
    with st.sidebar:
        st.markdown(
            "**Filters**",
            help="Choose a team or player to filter the maps. The team stats and xG timeline always show both teams.",
        )
        period = select_option("Half", [None, *periods], format_func=lambda p: data.PERIOD_NAMES.get(p, "Full match"),
                              key=f"half_{match_id}")
        team = select_option("Team", [None, *teams], format_func=lambda t: t or "Both teams",
                            key=f"team_{match_id}")
        choices = sorted(
            (player_id for player_id, player in players.items() if team in (None, player.team)),
            key=lambda player_id: players[player_id].name,
        )
        player = select_option(
            "Player", [None, *choices],
            format_func=lambda pid: "All players" if pid is None else f"{players[pid].name} · {players[pid].team}",
            key=f"player_{match_id}_{team}",
        )
    missing_lineups = [name for name in teams if not lineups[name]]
    if missing_lineups:
        names = " and ".join(missing_lineups)
        st.write(f"Minutes and line-up changes are missing for {names} because the line-up or match timing data is incomplete.")
    if player is not None and team is None:
        team = players[player].team
    return MatchView(match_id, teams, events, periods, players, lineups, period, team, player, providers.event_capabilities(events))


def show_pitch(figure, alt):
    with st.container(width=760):
        st.pyplot(figure, clear_figure=True, width="stretch", alt=alt)


def show_plotly(figure, key, label):
    st.plotly_chart(
        figure, width="stretch", theme=None, key=key, alt=label,
        config={"displaylogo": False, "scrollZoom": False, "modeBarButtonsToRemove": [
            "lasso2d", "select2d", "zoom2d", "zoomIn2d", "zoomOut2d", "pan2d", "autoScale2d",
        ]},
    )


def display_metric(label, value, *, rates=False):
    if pd.isna(value):
        return "—"
    if label == "Pass completion %":
        return f"{number(value, 1)}%"
    if label == "xG":
        return number(value, 2)
    return number(value, 1 if label == "Minutes" or rates else 0)


def comparison_table(columns, metrics, *, rates=False):
    table = pd.DataFrame(
        {name: [display_metric(metric, values[metric], rates=rates) for metric in metrics] for name, values in columns.items()},
        index=pd.Index(metrics, name="Stat"),
    )
    st.table(table.rename(index={
        "Pass completion %": "Pass completion",
        "Final-third pass entries": "Passes into the final third",
        "Shot goals": "Goals from shots",
    }))


def scoreline_detail(view):
    events = stats.filter_events(view.events, view.selected_period)
    goals = stats.scoring_events(events, view.teams)
    if goals.empty:
        return
    with st.expander("Goalscorers"):
        for team, column in zip(view.teams, st.columns(2)):
            column.markdown(f"**{team}**")
            scorers = {}
            for goal in goals.loc[goals["team"].eq(team)].itertuples():
                name = (goal.player or "Goal") if goal.type == "Shot" else "Own goal"
                scorers.setdefault(name, []).append(stats.football_clock(goal.period, goal.period_second))
            for name, times in scorers.items():
                column.write(f"{name} · {', '.join(times)}")
            if not scorers:
                column.write("No goals")


def timeline(view, key):
    scope = stats.filter_events(view.events, view.selected_period)
    xg = stats.shots(scope)["xg"]
    if "xg" not in view.capabilities or (len(xg) and xg.isna().all()):
        st.info("These shots have no xG data.")
        return
    show_plotly(charts.xg_timeline(view.events, view.periods, view.teams, view.selected_period), key, "Cumulative xG")
    missing = int(xg.isna().sum())
    if missing:
        st.write(f"The timeline leaves out {event_count(missing, 'Shots')} with no xG data.")


METRIC_REQUIREMENTS = {
    "Passes": {"passes"}, "Completed passes": {"pass_outcomes"}, "Pass completion %": {"pass_outcomes"},
    "Progressive passes": {"pass_outcomes", "progressive"}, "Final-third pass entries": {"pass_outcomes", "pass_locations"},
    "Shots": {"shots"}, "Shots on target": {"shot_outcomes"}, "Shot goals": {"shot_outcomes"},
    "xG": {"xg"}, "Shot assists": {"shot_assists"}, "Successful dribbles": {"dribbles"},
}


def qualified_metrics(view, metrics, events, *, player_team=None):
    if not view.events.attrs.get("imported"):
        return metrics
    available = view.capabilities.copy()
    if player_team:
        team_events = view.team_events(player_team)
        anonymous = set(team_events.loc[team_events["player_id"].isna(), "type"])
        if "Pass" in anonymous:
            available.difference_update(("passes", "pass_outcomes", "shot_assists"))
        if "Shot" in anonymous:
            available.difference_update(("shots", "xg"))
        if "Dribble" in anonymous:
            available.discard("dribbles")
    for metric in metrics:
        if not METRIC_REQUIREMENTS.get(metric, set()) <= available:
            metrics[metric] = float("nan")
    passes = stats.passes(events)
    if passes[["x", "y", "end_x", "end_y"]].isna().any(axis=None):
        for metric in ("Progressive passes", "Final-third pass entries"):
            if metric in metrics:
                metrics[metric] = float("nan")
    return metrics


def team_comparison(view):
    totals = {}
    for team in view.teams:
        events = view.team_events(team)
        totals[team] = qualified_metrics(view, stats.team_stats(events), events)
    return totals


def overview(view):
    activity(view, "overview")
    if "xg" in view.capabilities:
        left, table = st.columns((1.3, 1), gap="medium")
        with left:
            timeline(view, "overview_timeline")
    else:
        table = st.container()
    with table:
        comparison_table(team_comparison(view), OVERVIEW_METRICS)
    scoreline_detail(view)


def event_count(count, event):
    singular = {"Passes": "pass", "Ball receipts": "ball receipt", "Carries": "carry", "Shots": "shot"}
    return f"{count:,} {singular[event] if count == 1 else event.lower()}"


def activity(view, key):
    located_types = set(view.events.dropna(subset=["x", "y"])["type"])
    types = [label for label, event in stats.ACTIVITY_TYPES.items() if event in located_types]
    if not types:
        return
    event_name = st.radio(
        "Heatmap", types, horizontal=True,
        help="Each square shows how often the selected action happened there. Both maps use the same scale.",
        key=f"activity_{key}_{view.match_id}",
    )
    grids = {}
    for team in view.visible_teams:
        events = view.team_events(team, view.player)
        grids[team] = charts.activity_grid(events.loc[events["type"].eq(stats.ACTIVITY_TYPES[event_name])])
    maximum = max(grid["statistic"].max() for grid in grids.values())
    for (team, grid), col in zip(grids.items(), st.columns(len(grids), gap="medium")):
        with col:
            label = view.players[view.player].name if view.player is not None else team
            count = int(grid["statistic"].sum())
            if not count:
                st.markdown(f"**{label}**")
                st.info(f"No {event_name.lower()} to show on the map.")
                continue
            summary = event_count(count, event_name)
            st.markdown(f"**{label}** · {summary}")
            show_pitch(charts.heatmap_chart(grid, view.colors[team], maximum), f"{label} · {summary}")


def select_lineup(view, team):
    spells = view.lineups[team]
    phase = view.periods.get(view.selected_period)
    if phase:
        spells = [
            spell for spell in spells
            if spell.end_index > phase.first_index and spell.start_index <= phase.last_index
        ]
    if not spells:
        st.write("No line-up data for this period.")
        return []

    labels = ["All line-ups"]
    for spell in spells:
        start = max(spell.start, phase.start) if phase else spell.start
        end = min(spell.end, phase.start + phase.duration) if phase else spell.end
        labels.append(f"{stats.elapsed_label(start)} – {stats.elapsed_label(end)}")
    selected = select_option(
        "Line-up", list(range(len(labels))), format_func=labels.__getitem__,
        key=f"lineup_{view.match_id}_{view.selected_period}_{team}",
    )
    return [spells[selected - 1]] if selected else spells


def passing(view):
    st.header("Passing networks", anchor=False, help="Thicker lines mean the two players exchanged more passes. Only completed passes count.")
    for team, col in zip(view.visible_teams, st.columns(len(view.visible_teams), gap="medium")):
        with col:
            st.markdown(f"**{team}**")
            lineup, minimum = st.columns([3, 2], wrap=False)
            with lineup:
                spells = select_lineup(view, team)
            nodes, edges = stats.passing_network(view.team_events(team), spells, view.player)
            if edges.empty:
                st.info("No completed passes to show. Try another line-up or player.")
                continue
            maximum = int(edges["passes"].max())
            threshold = minimum.number_input(
                "Min. passes", min_value=1, max_value=maximum,
                value=min(2, maximum) if view.player is None else 1,
                key=f"edges_{view.match_id}_{view.selected_period}_{team}_{view.player}_{maximum}",
            )
            edges = edges.loc[edges["passes"].ge(threshold)]
            nodes = nodes.loc[nodes.index.isin(edges[["a", "b"]].to_numpy().ravel())]
            show_pitch(
                charts.network_chart(nodes, edges, view.players, view.colors[team], view.player),
                f"Passing networks · {team} · {len(nodes)} players",
            )
            with st.expander("Passes between teammates"):
                names = {pid: player.name for pid, player in view.players.items()}
                connections = edges.assign(a=edges["a"].map(names), b=edges["b"].map(names))
                st.dataframe(connections.rename(columns={"a": "Player", "b": "Teammate", "passes": "Completed passes"}),
                             hide_index=True, width="stretch")
    activity(view, "passing")


def shot_analysis(view):
    st.write("Bigger circles mean higher xG. Filled circles show goals. A cross means the shot has no xG value.")
    shot_groups = {}
    for team, col in zip(view.visible_teams, st.columns(len(view.visible_teams), gap="medium")):
        with col:
            label = view.players[view.player].name if view.player else team
            team_shots = stats.shots(view.team_events(team, view.player))
            shot_groups[team] = team_shots
            located = team_shots.dropna(subset=["x", "y"])
            xg = stats.total_xg(team_shots) if "xg" in view.capabilities else float("nan")
            value = display_metric("xG", xg)
            summary = f"{event_count(len(team_shots), 'Shots')} · {value} xG"
            st.markdown(f"**{label}** · {summary}")
            missing = len(team_shots) - len(located)
            if missing:
                st.write(f"The map leaves out {event_count(missing, 'Shots')} with no recorded location.")
            if not located.empty:
                show_pitch(charts.shot_map(located, view.colors[team]), f"Shot maps · {label} · {summary}")
    if "xg" in view.capabilities:
        timeline(view, "shots_timeline")
    displayed = pd.concat(shot_groups.values()).sort_values("event_index")
    if not displayed.empty:
        with st.expander("Shot details"):
            table = displayed[["team", "player", "shot_type", "shot_outcome", "xg"]].copy()
            table.insert(0, "Clock", [stats.football_clock(row.period, row.period_second) for row in displayed.itertuples()])
            table["shot_outcome"] = table["shot_outcome"].replace({
                "Off T": "Off target", "Saved To Post": "Saved onto the post",
                "Saved Off Target": "Saved (off target)", "Post": "Hit the woodwork",
            })
            for column in ("shot_type", "shot_outcome"):
                table[column] = table[column].fillna("—")
            table["xg"] = table["xg"].map(lambda value: number(value, 3))
            table.columns = ["Time", "Team", "Player", "Type", "Outcome", "xG"]
            st.dataframe(table, hide_index=True, width="stretch")


def select_players(view):
    choices = sorted(view.players, key=view.player_label)
    first_choices = [pid for pid in choices if view.players[pid].team in view.visible_teams]
    if not first_choices:
        st.info("No players found. Try another team.")
        return
    first = view.player
    if first is None:
        minutes = pd.Series({
            pid: stats.player_minutes(pid, view.lineups[view.players[pid].team], view.periods, view.selected_period)
            for pid in first_choices
        }).fillna(-1)
        appearances = stats.filter_events(view.events, view.selected_period)["player_id"].value_counts()
        first = max(first_choices, key=lambda pid: (minutes.at[pid], appearances.get(pid, 0)))
    left, right = st.columns(2)
    with left:
        first = select_option("Player", first_choices, default=first,
                             format_func=view.player_label, key=f"compare_first_{view.match_id}_{view.team}_{view.player}")
    with right:
        second = select_option("Compare with", [None, *(pid for pid in choices if pid != first)],
                              format_func=lambda pid: "Choose another player" if pid is None else view.player_label(pid),
                              key=f"compare_second_{view.match_id}_{first}")
    return [first, second] if second is not None else [first]


def player_analysis(view):
    selected = select_players(view)
    if not selected:
        return
    mode = st.radio("Player stats", ["Totals", "Per 90 minutes"], horizontal=True, key="stat_display")
    use_rates = mode == "Per 90 minutes"
    values = {}
    passing_groups = {}
    for pid in selected:
        team = view.players[pid].team
        minutes = stats.player_minutes(pid, view.lineups[team], view.periods, view.selected_period)
        events = view.team_events(team, pid)
        metrics = qualified_metrics(view, stats.player_stats(events, minutes), events, player_team=team)
        passing_groups[view.player_label(pid)] = stats.passes(events)
        values[view.player_label(pid)] = stats.per_90(metrics) if use_rates else metrics
    left, right = st.columns((1.15, 1), gap="medium")
    with left:
        comparison_table(values, list(next(iter(values.values()))), rates=use_rates)
        if use_rates and any(pd.isna(row["Minutes"]) or row["Minutes"] == 0 for row in values.values()):
            st.write("Stats per 90 need minutes played.")
    with right:
        st.markdown("**Radar chart**")
        show_plotly(charts.radar_chart(values.items()), "player_radar", "Player radar")
        with st.expander("How to read the radar"):
            st.write("Each ring shows a percentage of the limit for that stat. The chart stops at the outer ring, but the table shows the full value.")
            st.table(pd.DataFrame({"Outer ring": {axis: number(limit) for axis, limit in stats.RADAR_SCALES.items()}}).rename_axis("Stat"))
    if "pass_locations" in view.capabilities:
        pass_maps(passing_groups, dict(zip(passing_groups, charts.palette.get().teams)))
    first = selected[0]
    activity_view = replace(view, team=view.players[first].team, player=first)
    activity(activity_view, "player")


def pass_maps(groups, colors):
    st.header(
        "Pass maps", anchor=False,
        help="Coloured lines show completed passes. Grey lines show incomplete passes.",
    )
    for (name, group), column in zip(groups.items(), st.columns(len(groups), gap="medium")):
        with column:
            located = group.dropna(subset=["x", "y", "end_x", "end_y"])
            known = located.loc[~located["pass_outcome"].isin(["Unknown", "Unrecorded"])]
            completed = stats.completed(known)
            if not known.empty:
                st.markdown(f"**{name}** · {completed.sum():,} of {event_count(len(known), 'Passes')} completed")
                show_pitch(charts.pass_map(known, completed, colors[name]), f"Pass maps · {name}")
            else:
                st.markdown(f"**{name}**")
            if len(known) < len(group):
                missing = event_count(len(group) - len(known), "Passes")
                st.write(f"The map skips {missing} because the location or outcome is missing.")
            elif group.empty:
                st.info("No passes to show.")


def team_analysis(view):
    st.header("Team comparison", anchor=False)
    comparison_table(team_comparison(view), (
        "Shots", "Shots on target", "Shot goals", "xG", "Passes", "Completed passes", "Pass completion %",
        "Progressive passes", "Shot assists", "Successful dribbles", "Final-third pass entries",
    ))
    scoped = {team: view.team_events(team, view.player) for team in view.visible_teams}
    passing_groups = {team: stats.passes(events) for team, events in scoped.items()}
    if "pass_locations" in view.capabilities:
        if view.player:
            name = view.player_label(view.player)
            pass_maps({name: passing_groups[view.team]}, {name: view.colors[view.team]})
        else:
            pass_maps(passing_groups, view.colors)
    show_zones = {"pass_locations", "pass_outcomes"} <= view.capabilities and all(
        group[["x", "end_x", "end_y"]].notna().all(axis=None) for group in passing_groups.values()
    )
    show_shots = "shot_outcomes" in view.capabilities
    if not (show_zones or show_shots):
        return
    columns = iter(st.columns(int(show_zones) + int(show_shots), gap="medium"))
    if show_zones:
        with next(columns):
            st.markdown("**Where passes enter the final third**")
            entries = {
                team: stats.entry_zones(group)
                for team, group in passing_groups.items()
            }
            show_plotly(charts.distribution_chart(entries, view.colors), "entry_distribution", "Where passes enter the final third")
    if show_shots:
        with next(columns):
            st.markdown("**Shots by outcome**")
            labels = ["Goal", "Saved", "Blocked", "Off target", "Other"]
            outcomes = {}
            for team, events in scoped.items():
                grouping = stats.shots(events)["shot_outcome"].replace({
                    "Saved To Post": "Saved", "Saved Off Target": "Off target", "Off T": "Off target",
                    "Post": "Off target", "Wayward": "Off target",
                })
                grouping = grouping.where(grouping.isin(labels), "Other")
                outcomes[team] = grouping.value_counts().reindex(labels, fill_value=0)
            show_plotly(charts.distribution_chart(outcomes, view.colors), "shot_distribution", "Shots by outcome")


def metric_definitions():
    with st.expander("How the stats work"):
        for definition in (
            "**Pass completion** is the percentage of attempted passes that reached a teammate.",
            "A **progressive pass** reaches a teammate at least 10 units closer to the centre of the opposing goal, on a 120 × 80 pitch. Restarts don’t count.",
            "**Passes into the final third** start outside it and reach a teammate inside it.",
            "A **shot assist** is a pass that sets up a shot, whether it goes in or not.",
            "A **successful dribble** means the player got past an opponent with the ball.",
            "**Expected goals (xG)** estimates the chance of a shot going in. A team’s total xG is the sum of its shot values.",
            "For **per 90** stats, divide the total by minutes played and multiply by 90. Minutes played include stoppage time.",
        ):
            st.write(definition)


def select_upload():
    with st.sidebar:
        upload = st.file_uploader("Event file (CSV or JSON)", type=["csv", "json"], key="event_file")
    if upload is None:
        st.session_state.pop("upload_id", None)
        st.session_state.pop("imported_match", None)
        st.info("Upload a CSV or JSON file with events from one match. The README lists the fields you need.")
        st.stop()
    content = upload.getvalue()
    suffix = upload.name.rsplit(".", 1)[-1].lower()
    identity = f"{suffix}_{sha256(content).hexdigest()}"
    # Retain only the current private upload within this browser session.
    if st.session_state.get("upload_id") != identity:
        st.session_state.pop("upload_id", None)
        st.session_state.pop("imported_match", None)
        try:
            imported = load_upload(content, upload.name)
        except EventImportError as exc:
            st.error(str(exc))
            st.stop()
        st.session_state.upload_id = identity
        st.session_state.imported_match = imported
    imported = st.session_state.imported_match
    teams = imported.teams
    home, away = teams
    if not imported.metadata.get("home_team"):
        home = st.sidebar.selectbox("Home team", teams, key=f"home_{identity}")
        away = next(team for team in teams if team != home)
    match = dict(imported.metadata, home_team=home, away_team=away)
    return identity, match, imported.events


def select_source():
    with st.sidebar:
        st.header("MatchLens", anchor=False)
        source_labels = {
            "statsbomb": "StatsBomb Open Data",
            "upload": "Upload club events",
        }
        source_id = select_option(
            "Data source", list(source_labels), format_func=source_labels.get, key="provider",
        )
        scheme = active_scheme()
    charts.palette.set(charts.DARK if scheme == "dark" else charts.LIGHT)
    charts.source.set("StatsBomb" if source_id == "statsbomb" else "Club upload")

    return source_id


def run():
    st.set_page_config(page_title="MatchLens", layout="wide")
    # Keep the temporary allocations for different sessions from stacking up.
    with APP_RUN_LOCK:
        show_app()


def show_app():
    source_id = select_source()
    lineup_data = {}
    if source_id == "upload":
        match_id, match, events = select_upload()
        competition, season = "Uploaded match", None
    else:
        st.session_state.pop("upload_id", None)
        st.session_state.pop("imported_match", None)
        provider = providers.StatsBombProvider()
        match_id, match, competition, season, _ = select_match(provider, source_id)
        try:
            with st.spinner("Loading match data…"):
                events = provider.events(match_id)
        except data.DataUnavailable as exc:
            st.warning(str(exc))
            st.button("Try again", type="primary")
            return
        try:
            lineup_data = provider.lineups(match_id)
        except data.DataUnavailable:
            st.write("Line-ups didn’t load. Player details come from the match events.")

    shootout = events.attrs.get("shootout", {})
    teams = match["home_team"], match["away_team"]
    penalties = [shootout[team] for team in teams] if all(team in shootout for team in teams) else None
    show_header(match, competition, season, penalties)
    view = prepare_view(match_id, match, events, lineup_data)
    if source_id == "statsbomb":
        with st.sidebar.container(gap="xxsmall"):
            st.image(str(charts.LOGO), width=120, alt="StatsBomb")
            st.markdown(f"[About this data]({provider.source_url})")
    show_analysis(view, source_id)


def show_analysis(view, source_id):
    views = {
        "Overview": overview,
        "Passing": passing,
        "Shots & xG": shot_analysis,
        "Players": player_analysis,
        "Teams": team_analysis,
    }
    required = {"Passing": "network", "Shots & xG": "shots", "Players": "players"}
    pages = [page for page in views if page not in required or required[page] in view.capabilities]
    page = st.segmented_control(
        "Analysis view", pages, default="Overview",
        key=f"page_{source_id}_{view.match_id}", label_visibility="collapsed",
    ) or "Overview"
    filters = []
    if view.selected_period:
        filters.append(data.PERIOD_NAMES[view.selected_period])
    if view.team and page != "Players":
        filters.append(view.player_label(view.player) if view.player else view.team)
    if filters:
        st.write(" · ".join(filters))
    views[page](view)
    metric_definitions()
