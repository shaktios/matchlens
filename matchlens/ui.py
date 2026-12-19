"""Streamlit match selection, filters, and analysis views."""

from dataclasses import dataclass, replace
from html import escape
from hashlib import sha256

import pandas as pd
import streamlit as st

from . import analysis as stats
from . import charts, data, providers
from .appearance import active_scheme
from .i18n import date, language, number, tr
from .imports import ImportError as EventImportError, load_upload

PAGES = ("Overview", "Passing", "Shots & xG", "Player Analysis", "Team Analysis")
OVERVIEW_METRICS = ("xG", "Shots", "Shots on target", "Passes", "Pass completion %", "Final-third pass entries")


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


def localized_select(label, options, *, key, format_func=str, index=0):
    # Streamlit sends formatted labels for selectboxes. Remount on language change
    # and carry over the canonical value to avoid stale labels in widget state.
    state_key = f"selection_{key}"
    previous = st.session_state.get(state_key, options[index])
    index = options.index(previous) if previous in options else index
    selected = st.selectbox(label, options, index=index, format_func=format_func, key=f"{key}_{language.get()}")
    if selected not in options:
        selected = options[index]
    st.session_state[state_key] = selected
    return selected


def fetch(fetcher, *args):
    try:
        with st.spinner(tr("Loading match data…")):
            return fetcher(*args)
    except data.DataUnavailable as exc:
        st.warning(tr(str(exc)))
        st.button(tr("Retry"), type="primary")
        st.stop()


def score_text(match):
    if pd.isna(match.get("home_score")) or pd.isna(match.get("away_score")):
        return "–"
    return f"{int(match['home_score'])}–{int(match['away_score'])}"


def select_match(provider, source_id):
    catalog = fetch(provider.competitions)
    if catalog.empty:
        st.info(tr("No competitions are available."))
        st.stop()
    with st.sidebar:
        st.header(tr("Match selection"))
        available = catalog.drop_duplicates("competition_id").set_index("competition_id")
        labels = {}
        for competition_id, row in available.iterrows():
            gender = str(row.get("competition_gender", "")).lower()
            division = "Women" if gender == "female" else "Men" if gender == "male" else None
            parts = [row.get("country_name"), row["competition_name"], division]
            labels[competition_id] = " · ".join(tr(str(part)) for part in parts if pd.notna(part) and part)
        competitions = sorted(labels, key=labels.get)
        default_competition = 43 if source_id == "statsbomb" else "no1"
        competition = localized_select(tr("Competition"), competitions, format_func=labels.get,
                                   index=competitions.index(default_competition) if default_competition in competitions else 0,
                                   key=f"competition_{source_id}")
        seasons = catalog.loc[catalog["competition_id"].eq(competition)].dropna(subset=["season_id"]).drop_duplicates("season_id")
        seasons = seasons.sort_values("season_name", ascending=False).set_index("season_id")
        if seasons.empty:
            st.info(tr("This competition has no verified open data feed in MatchLens."))
            st.link_button(tr("Find schedules and results at NFF"), providers.NFF_DIRECTORY)
            st.stop()
        season = localized_select(tr("Season"), seasons.index.tolist(), format_func=seasons["season_name"].get,
                              key=f"season_{competition}")
    schedule = fetch(provider.matches, competition, season)
    if schedule.empty:
        st.info(tr("No matches are available for this competition and season. Choose another season in the sidebar."))
        st.stop()
    schedule = schedule.set_index("match_id")
    with st.sidebar:
        labels = {
            match_id: f"{date(row['match_date'])} · {row['home_team']} {score_text(row)} {row['away_team']}"
            for match_id, row in schedule.iterrows()
        }
        matching_ids = schedule.index.tolist()
        match_id = localized_select(tr("Match"), matching_ids, format_func=labels.get, key=f"match_{competition}_{season}")
    return match_id, schedule.loc[match_id], available.loc[competition, "competition_name"], seasons.loc[season, "season_name"], schedule


def show_header(match, competition, season):
    heading = " / ".join(tr(value) for value in (competition, season) if value)
    st.caption(f"{heading}  ·  {date(match.get('match_date'))}")
    st.markdown(
        '<h2 class="match-score">'
        f'<span>{escape(str(match["home_team"]))}</span> '
        f'<strong>{escape(score_text(match))}</strong> '
        f'<span>{escape(str(match["away_team"]))}</span> '
        '</h2>',
        unsafe_allow_html=True,
    )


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
        st.divider()
        st.header(tr("Analysis filters"))
        period = localized_select(tr("Half"), [None, *periods], format_func=lambda p: tr(data.PERIOD_NAMES.get(p, "Full match")),
                              key=f"half_{match_id}")
        team = localized_select(tr("Team"), [None, *teams], format_func=lambda t: t or tr("Both teams"),
                            key=f"team_{match_id}")
        choices = sorted(
            (player_id for player_id, player in players.items() if team in (None, player.team)),
            key=lambda player_id: players[player_id].name,
        )
        player = localized_select(
            tr("Player"), [None, *choices],
            format_func=lambda pid: tr("All players") if pid is None else f"{players[pid].name} · {players[pid].team}",
            key=f"player_{match_id}_{team}",
        )
        st.caption(tr("Team and player filters focus event charts. The team comparison and xG timeline retain both sides."))
    if any(not lineups[team_name] for team_name in teams):
        st.caption(tr("Starting XI data is incomplete. Lineup periods and minutes are unavailable for the affected team."))
    if player is not None and team is None:
        team = players[player].team
    return MatchView(match_id, teams, events, periods, players, lineups, period, team, player, providers.event_capabilities(events))


def show_pitch(figure):
    st.pyplot(figure, width="stretch")


def show_plotly(figure, key):
    st.plotly_chart(figure, width="stretch", theme=None, key=key,
                    config={"displaylogo": False, "scrollZoom": False, "modeBarButtonsToRemove": ["lasso2d", "select2d"]})


def display_metric(label, value, *, rates=False):
    if pd.isna(value):
        return "—"
    if label == "Pass completion %":
        spacing = "\u00a0" if language.get() == "nb" else ""
        return f"{number(value, 1)}{spacing}%"
    if label == "xG":
        return number(value, 2)
    return number(value, 1 if label == "Minutes" or rates else 0)


def comparison_table(columns, metrics, *, rates=False):
    table = pd.DataFrame(
        {name: [display_metric(metric, values[metric], rates=rates) for metric in metrics] for name, values in columns.items()},
        index=pd.Index([tr(metric) for metric in metrics], name=tr("Metric")),
    )
    st.table(table)


def scoreline_detail(view):
    played = view.events
    goals = stats.scoring_events(played, view.teams)
    if goals.empty:
        return
    for team, col in zip(view.teams, st.columns(2)):
        with col:
            entries = []
            for goal in goals.loc[goals["team"].eq(team)].itertuples():
                clock = stats.football_clock(goal.period, goal.period_second)
                name = goal.player if goal.type == "Shot" and goal.player else tr("Own goal")
                entries.append(f"{clock} {name}")
            st.caption(f"{team} · " + ("  /  ".join(entries) if entries else tr("No goals")))


def timeline(view, key):
    scope = stats.filter_events(view.events, view.selected_period)
    if view.events.attrs.get("imported") and not stats.shots(scope)["xg"].notna().any():
        st.info(tr("A cumulative xG chart requires recorded shot xG."))
        return
    show_plotly(charts.xg_timeline(view.events, view.periods, view.teams, view.selected_period), key)
    st.caption(tr("Dots mark goals. The clock includes stoppage time. Dotted lines mark period changes."))
    missing = int(stats.shots(scope)["xg"].isna().sum())
    if missing:
        st.caption(tr("{count} shots lack an xG value. The curve sums available values.", count=number(missing)))


METRIC_REQUIREMENTS = {
    "Passes": {"passes"}, "Completed passes": {"pass_outcomes"}, "Pass completion %": {"pass_outcomes"},
    "Progressive passes": {"pass_outcomes", "progressive"}, "Final-third pass entries": {"pass_outcomes", "pass_locations"},
    "Shots": {"shots"}, "Shots on target": {"shot_outcomes"}, "Shot goals": {"shot_outcomes"},
    "xG": {"xg"}, "Shot assists": {"shot_assists"}, "Successful dribbles": {"dribbles"},
}


def qualified_metrics(view, metrics, events):
    if view.events.attrs.get("imported"):
        for metric in metrics:
            if not METRIC_REQUIREMENTS.get(metric, set()) <= view.capabilities:
                metrics[metric] = float("nan")
        passes = stats.passes(events)
        shots = stats.shots(events)
        if not passes.empty and passes[["x", "y", "end_x", "end_y"]].isna().any(axis=None):
            for metric in ("Progressive passes", "Final-third pass entries"):
                if metric in metrics:
                    metrics[metric] = float("nan")
        if not shots.empty and shots["xg"].isna().any():
            metrics["xG"] = float("nan")
    return metrics


def team_comparison(view):
    return {
        team: qualified_metrics(view, stats.team_stats(events), events)
        for team in view.teams
        for events in (view.team_events(team),)
    }


def overview(view):
    st.subheader(tr("Match summary"))
    scoreline_detail(view)
    left, right = st.columns((1.65, 1), gap="large")
    with left:
        st.markdown(f"**{tr('Cumulative xG')}**")
        timeline(view, "overview_timeline")
    with right:
        st.markdown(f"**{tr('Team comparison')}**")
        comparison_table(team_comparison(view), OVERVIEW_METRICS)
    activity(view, "overview")


def activity(view, key):
    st.subheader(tr("Event activity"))
    located_types = view.events.dropna(subset=["x", "y"])["type"]
    types = [label for label, event in stats.ACTIVITY_TYPES.items() if located_types.eq(event).any()]
    if not types:
        st.info(tr("No coordinates are available for an activity heatmap."))
        return
    event_name = localized_select(tr("Event type"), types, format_func=tr, key=f"activity_{key}_{view.match_id}")
    st.caption(tr("Heatmaps count recorded event locations in each zone. Continuous player tracking data is unavailable."))
    grids = {}
    for team in view.visible_teams:
        events = view.team_events(team, view.player)
        grids[team] = charts.activity_grid(events.loc[events["type"].eq(stats.ACTIVITY_TYPES[event_name])])
    maximum = max(grid["statistic"].max() for grid in grids.values())
    for (team, grid), col in zip(grids.items(), st.columns(len(grids), gap="large")):
        with col:
            label = view.players[view.player].name if view.player is not None else team
            st.markdown(f"**{label}**")
            count = int(grid["statistic"].sum())
            if count == 0:
                st.info(tr("No recorded locations for this selection."))
                continue
            st.caption(tr("{count} located events", count=number(count)))
            show_pitch(charts.heatmap_chart(grid, view.colors[team], maximum))


def passing(view):
    st.subheader(tr("Passing networks"))
    st.caption(tr("Links count completed passes in both directions. Nodes average pass origins and reception locations. Shirts use jersey numbers where available."))
    for team, col in zip(view.visible_teams, st.columns(len(view.visible_teams), gap="large")):
        with col:
            st.markdown(f"**{team}**")
            events = view.team_events(team)
            spells = view.lineups[team]
            phase = view.periods.get(view.selected_period)
            if phase:
                spells = [spell for spell in spells
                          if spell.end_index > phase.first_index and spell.start_index <= phase.last_index]
            def spell_label(spell):
                start = max(spell.start, phase.start) if phase else spell.start
                end = min(spell.end, phase.start + phase.duration) if phase else spell.end
                return tr("{start} – {end} elapsed", start=stats.elapsed_label(start), end=stats.elapsed_label(end))
            if spells:
                selected = localized_select(tr("Lineup period"), [None, *range(len(spells))],
                                        format_func=lambda i: tr("All lineup periods") if i is None else spell_label(spells[i]),
                                        key=f"lineup_{view.match_id}_{view.selected_period}_{team}")
                if selected is not None:
                    spells = [spells[selected]]
                st.caption(tr("Lineup windows follow substitutions and permanent departures."))
            else:
                st.caption(tr("Lineup windows are unavailable for this selection."))
            nodes, edges = stats.passing_network(events, spells, view.player)
            if edges.empty:
                st.info(tr("No completed passing connections in this selection."))
                continue
            threshold = st.number_input(tr("Minimum passes per connection"), min_value=1, max_value=int(edges["passes"].max()),
                                        value=min(2 if view.player is None else 1, int(edges["passes"].max())),
                                        key=f"edges_{view.match_id}_{view.selected_period}_{team}_{view.player}")
            edges = edges.loc[edges["passes"].ge(threshold)]
            nodes = nodes.loc[nodes.index.isin(edges[["a", "b"]].to_numpy().ravel())]
            show_pitch(charts.network_chart(nodes, edges, view.players, view.colors[team], view.player))
            with st.expander(tr("Passing connections")):
                names = {pid: player.name for pid, player in view.players.items()}
                connections = edges.assign(a=edges["a"].map(names), b=edges["b"].map(names))
                st.dataframe(connections.rename(columns={"a": tr("Player"), "b": tr("Teammate"), "passes": tr("Completed passes")}),
                             hide_index=True, width="stretch")
    activity(view, "passing")


def shot_analysis(view):
    st.subheader(tr("Shot maps"))
    st.caption(tr("Marker area increases with recorded xG. Filled circles show goals, open circles show other shots, and crosses show shots with unavailable xG."))
    shot_groups = {}
    for team, col in zip(view.visible_teams, st.columns(len(view.visible_teams), gap="large")):
        with col:
            st.markdown(f"**{team}**")
            team_shots = stats.shots(view.team_events(team, view.player))
            shot_groups[team] = team_shots
            located = team_shots.dropna(subset=["x", "y"])
            xg = stats.total_xg(team_shots) if "xg" in view.capabilities else float("nan")
            value = display_metric("xG", xg)
            st.caption(tr("{count} shots · {xg} xG", count=number(len(team_shots)), xg=value))
            if len(located) != len(team_shots):
                st.caption(tr("{count} shots lack pitch coordinates.", count=number(len(team_shots) - len(located))))
            if located.empty:
                st.info(tr("No shot locations in this selection."))
            else:
                show_pitch(charts.shot_map(located, view.colors[team]))
    st.subheader(tr("Cumulative xG"))
    timeline(view, "shots_timeline")
    displayed = pd.concat(shot_groups.values()).sort_values("event_index")
    if not displayed.empty:
        with st.expander(tr("Shot log")):
            table = displayed[["team", "player", "shot_type", "shot_outcome", "xg"]].copy()
            table.insert(0, "Clock", [stats.football_clock(row.period, row.period_second) for row in displayed.itertuples()])
            for column in ("shot_type", "shot_outcome"):
                table[column] = table[column].map(lambda value: tr(value) if pd.notna(value) else "—")
            table["xg"] = table["xg"].map(lambda value: number(value, 3))
            table.columns = [tr(label) for label in ("Clock", "Team", "Player", "Type", "Outcome", "xG")]
            st.dataframe(table, hide_index=True, width="stretch")


def player_analysis(view):
    st.subheader(tr("Player comparison"))
    choices = sorted(view.players, key=view.player_label)
    if not choices:
        st.info(tr("No player names are available for this match."))
        return
    first_choices = [pid for pid in choices if view.team is None or view.players[pid].team == view.team] or choices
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
        first = localized_select(tr("Player"), first_choices, index=first_choices.index(first),
                             format_func=view.player_label, key=f"compare_first_{view.match_id}_{view.team}_{view.player}")
    with right:
        second = localized_select(tr("Compare with"), [None, *(pid for pid in choices if pid != first)],
                              format_func=lambda pid: tr("Choose a second player") if pid is None else view.player_label(pid),
                              key=f"compare_second_{view.match_id}_{first}")
    use_rates = st.radio(tr("Stat display"), ["Totals", "Per 90"], format_func=tr, horizontal=True, key="stat_display") == "Per 90"
    values = {}
    for pid in (first, second):
        if pid is None:
            continue
        team = view.players[pid].team
        minutes = stats.player_minutes(pid, view.lineups[team], view.periods, view.selected_period)
        events = view.team_events(team, pid)
        metrics = qualified_metrics(view, stats.player_stats(events, minutes), events)
        values[view.player_label(pid)] = stats.per_90(metrics) if use_rates else metrics
    left, right = st.columns((1, 1.15), gap="large")
    with left:
        st.markdown(f"**{tr('Player statistics')}**")
        comparison_table(values, list(next(iter(values.values()))), rates=use_rates)
        if use_rates:
            st.caption(tr("Volume metrics use 90 ÷ minutes played. Rates are unavailable at zero or unknown minutes and can be volatile for short appearances."))
    with right:
        st.markdown(f"**{tr('Player radar')}**")
        show_plotly(charts.radar_chart(values.items()), "player_radar")
        st.caption(tr("Each ring shows a percentage of the fixed axis maximum. Totals and per-90 views use the same maxima. Values above the maximum are clipped on the radar."))
        with st.expander(tr("Radar scale maxima")):
            st.table(pd.DataFrame({tr("Maximum"): {tr(axis): number(limit) for axis, limit in stats.RADAR_SCALES.items()}}).rename_axis(tr("Metric")))
    activity_view = replace(view, team=view.players[first].team, player=first)
    activity(activity_view, "player")


def team_analysis(view):
    st.subheader(tr("Team comparison"))
    comparison_table(team_comparison(view), (
        "Shots", "Shots on target", "Shot goals", "xG", "Passes", "Completed passes", "Pass completion %",
        "Progressive passes", "Shot assists", "Successful dribbles", "Final-third pass entries",
    ))
    scoped = {team: view.team_events(team, view.player) for team in view.visible_teams}
    passing_groups = {team: stats.passes(events) for team, events in scoped.items()}
    if "pass_locations" in view.capabilities:
        st.subheader(tr("Passing patterns"))
        st.caption(tr("Lines run from pass origin to destination. Coloured trails show completed passes, and grey trails show other attempts."))
        for (team, passes), col in zip(passing_groups.items(), st.columns(len(passing_groups), gap="large")):
            with col:
                st.markdown(f"**{team}**")
                usable = passes.loc[~passes["pass_outcome"].eq("Unknown")].dropna(subset=["x", "y", "end_x", "end_y"])
                if usable.empty:
                    st.info(tr("No passes with pitch coordinates in this selection."))
                else:
                    show_pitch(charts.pass_map(usable, stats.completed(usable), view.colors[team]))
    show_zones = {"pass_locations", "pass_outcomes"} <= view.capabilities
    show_shots = "shot_outcomes" in view.capabilities
    if not (show_zones or show_shots):
        return
    st.subheader(tr("Attacking zones and shot distribution"))
    columns = iter(st.columns(int(show_zones) + int(show_shots), gap="large"))
    if show_zones:
        with next(columns):
            st.markdown(f"**{tr('Completed passes into final-third zones')}**")
            entries = {
                team: stats.zones(group.loc[group["x"].lt(80) & stats.completed(group)], destination=True)
                for team, group in passing_groups.items()
            }
            show_plotly(charts.distribution_chart(entries, view.colors), "entry_distribution")
    if show_shots:
        with next(columns):
            st.markdown(f"**{tr('Shots by outcome')}**")
            labels = ["Goal", "Saved", "Blocked", "Off target", "Other"]
            outcomes = {}
            for team, events in scoped.items():
                grouping = stats.shots(events)["shot_outcome"].replace({
                    "Saved To Post": "Saved", "Saved Off Target": "Off target", "Off T": "Off target",
                    "Post": "Off target", "Wayward": "Off target",
                })
                grouping = grouping.where(grouping.isin(labels), "Other")
                outcomes[team] = grouping.value_counts().reindex(labels, fill_value=0)
            show_plotly(charts.distribution_chart(outcomes, view.colors), "shot_distribution")


def metric_definitions():
    with st.expander(tr("Metric definitions")):
        for definition in (
            "Pass completion uses completed passes divided by attempts. A progressive pass is completed outside a restart and moves at least 10 pitch units closer to the centre of goal.",
            "Shot assists are recorded passes that directly set up a shot, including goals. Successful dribbles are recorded as complete.",
            "xG sums the provider's recorded values. Final-third entries count completed passes from outside to inside the attacking third.",
            "Player minutes use recorded lineup intervals and include stoppage time. Per-90 rates divide by those minutes and multiply by 90.",
        ):
            st.write(tr(definition))


def fixture_overview(schedule):
    st.info(tr("This source provides fixtures and results. Event analyses, lineups and standings are unavailable."))
    st.link_button(tr("Find schedules and results at NFF"), providers.NFF_DIRECTORY)
    st.subheader(tr("Available matches"))
    rows = [
        {
            tr("Date"): date(match.get("match_date")), tr("Home"): match["home_team"],
            tr("Score"): score_text(match), tr("Away"): match["away_team"],
            tr("Round"): round_label(match.get("round")),
        }
        for _, match in schedule.iterrows()
    ]
    st.dataframe(rows, hide_index=True, width="stretch")


def round_label(label):
    if not isinstance(label, str):
        return "—"
    prefix, _, suffix = label.partition(" ")
    return tr(f"{prefix} {{number}}", number=suffix) if prefix in {"Matchday", "Round"} else tr(label)


def select_upload():
    with st.sidebar:
        st.caption(tr("Upload real events for one match as CSV or JSON. Files are processed in this session."))
        upload = st.file_uploader(tr("Event file (CSV or JSON)"), type=["csv", "json"], max_upload_size=20)
    if upload is None:
        st.info(tr("Choose a CSV or JSON file to start. See the README for the input schema."))
        st.stop()
    content = upload.getvalue()
    identity = sha256(upload.name.rsplit(".", 1)[-1].lower().encode() + b"\0" + content).hexdigest()
    # Retain only the current private upload within this browser session.
    if st.session_state.get("upload_id") != identity:
        try:
            imported = load_upload(content, upload.name)
        except EventImportError as exc:
            st.error(tr(str(exc), row=exc.row))
            st.stop()
        st.session_state.upload_id = identity
        st.session_state.imported_match = imported
    imported = st.session_state.imported_match
    teams = imported.teams
    home, away = teams
    if not imported.metadata.get("home_team"):
        home = st.sidebar.selectbox(tr("Home team"), teams, key=f"home_{identity}")
        away = next(team for team in teams if team != home)
    match = dict(imported.metadata, home_team=home, away_team=away)
    return identity, match, imported.events


def run():
    st.set_page_config(page_title="MatchLens", layout="wide")
    st.markdown(
        """<style>
        .block-container { max-width: 1460px; padding-top: 2rem; padding-bottom: 2.5rem; }
        .match-score { display: flex; flex-wrap: wrap; gap: 0.35em 0.65em; align-items: baseline;
                       padding: 0.2rem 0 0.85rem; font-size: clamp(1.6rem, 3vw, 2.7rem);
                       line-height: 1.15; letter-spacing: -0.045em; }
        .match-score strong { font-variant-numeric: tabular-nums; }
        [data-testid="stSidebar"] [data-testid="stHeading"] h2 { font-size: 1.06rem; }
        </style>""",
        unsafe_allow_html=True,
    )
    st.title("MatchLens", anchor=False)
    with st.sidebar:
        language.set(st.selectbox("Språk / Language", ["nb", "en"],
                                  format_func={"nb": "Norsk bokmål", "en": "English"}.get, key="language"))
        st.caption(tr("Appearance follows your system by default. Use the app menu to choose Light, Dark or System."))
        source_labels = {
            "statsbomb": "StatsBomb Open Data",
            "norway": "Norwegian fixtures and results",
            "upload": "Upload club events",
        }
        source_id = localized_select(tr("Data source"), list(source_labels),
                                 format_func=lambda key: tr(source_labels[key]), key="provider")
        scheme = active_scheme()
    charts.palette.set(charts.DARK if scheme == "dark" else charts.LIGHT)
    charts.source.set("StatsBomb" if source_id == "statsbomb" else "Club upload")

    lineup_data = {}
    if source_id == "upload":
        match_id, match, events = select_upload()
        show_header(match, "Uploaded match", None)
        st.caption(tr("The upload only enables analyses supported by recorded fields. Blank statistics are unavailable."))
    else:
        provider = providers.StatsBombProvider() if source_id == "statsbomb" else providers.OpenFootballProvider()
        with st.sidebar:
            if source_id == "statsbomb":
                st.image(str(charts.LOGO), width=120)
            name = "StatsBomb Open Data" if source_id == "statsbomb" else "OpenFootball"
            st.caption(tr("Data provided by {source}.", source=f"[{name}]({provider.source_url})"))
        match_id, match, competition, season, schedule = select_match(provider, source_id)
        show_header(match, competition, season)
        if not isinstance(provider, providers.EventProvider):
            penalties = match.get("penalties")
            if isinstance(penalties, list):
                st.caption(f"{tr('Penalty shootout')} · {match['home_team']} {penalties[0]}–{penalties[1]} {match['away_team']}")
            fixture_overview(schedule)
            return
        try:
            with st.spinner(tr("Loading match data…")):
                events = provider.events(match_id)
        except data.DataUnavailable as exc:
            st.warning(tr(str(exc)))
            st.info(tr("This match has no advanced event data."))
            st.button(tr("Retry"), type="primary")
            return
        try:
            lineup_data = provider.lineups(match_id)
        except data.DataUnavailable:
            st.caption(tr("Lineup records are unavailable. Using starting XI and player details recorded in the event feed."))

    view = prepare_view(match_id, match, events, lineup_data)
    shootout = view.events.attrs.get("shootout", {})
    if all(team in shootout for team in view.teams):
        home, away = view.teams
        st.caption(f"{tr('Penalty shootout')} · {home} {shootout[home]}–{shootout[away]} {away}")
    views = dict(zip(PAGES, (overview, passing, shot_analysis, player_analysis, team_analysis)))
    required = {"Passing": "network", "Shots & xG": "shots", "Player Analysis": "players"}
    pages = [page for page in PAGES if page not in required or required[page] in view.capabilities]
    page = st.segmented_control(tr("Analysis view"), pages, default=PAGES[0], format_func=tr,
                                key=f"page_{source_id}_{match_id}", label_visibility="collapsed")
    views[page or PAGES[0]](view)
    metric_definitions()
