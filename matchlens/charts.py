"""Pitch and interactive charts with a common visual system and source credit."""

from base64 import b64encode
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.figure import Figure
from matplotlib.image import imread
from mplsoccer import Pitch

from .analysis import RADAR_SCALES, football_clock, scoring_events, shots
from .formatting import number


@dataclass(frozen=True)
class Palette:
    background: str
    pitch: str
    grid: str
    text: str
    muted: str
    lines: str
    teams: tuple[str, str]


LIGHT = Palette("#fcfcfa", "#eff3ee", "#d9e1da", "#1e2b29", "#50615e", "#82968b", ("#17675e", "#a34f37"))
DARK = Palette("#171b1c", "#222a2a", "#394243", "#edf1ef", "#aab8b5", "#778986", ("#78cbbb", "#ed9a7c"))
palette = ContextVar("palette", default=LIGHT)
source = ContextVar("source", default="StatsBomb")
LOGO = Path(__file__).resolve().parents[1] / "assets" / "statsbomb.png"


def pitch_chart():
    style = palette.get()
    fig = Figure(figsize=(7, 5), facecolor=style.background, dpi=145)
    ax = fig.add_axes((0.04, 0.105, 0.92, 0.86))
    pitch = Pitch(pitch_type="statsbomb", pitch_color=style.pitch, line_color=style.lines,
                  linewidth=0.9, line_zorder=2, pad_left=2, pad_right=2, pad_top=2, pad_bottom=2)
    pitch.draw(ax=ax)
    if source.get() == "StatsBomb":
        logo_ax = fig.add_axes((0.055, 0.021, 0.20, 0.055), zorder=10)
        logo_ax.imshow(imread(LOGO))
        logo_ax.axis("off")
    else:
        fig.text(0.055, 0.03, source.get(), fontsize=11, color=style.muted)
    fig.text(0.945, 0.03, "Attack →", ha="right", fontsize=11, color=style.muted)
    return fig, ax, pitch


def network_chart(nodes, edges, players, color, focus=None):
    style = palette.get()
    fig, ax, pitch = pitch_chart()
    for edge in edges.itertuples(index=False):
        a, b = nodes.loc[edge.a], nodes.loc[edge.b]
        ax.plot([a.x, b.x], [a.y, b.y], color=color, alpha=0.36, zorder=3,
                lw=min(7.5, 0.65 + edge.passes * 0.23), solid_capstyle="round")
    for player_id, node in nodes.iterrows():
        player = players.get(player_id)
        label = str(player_id)
        if player:
            words = player.name.split()
            initials = words[0][0] + (words[-1][0] if len(words) > 1 else "")
            label = str(player.number) if player.number is not None else initials
        pitch.scatter(node.x, node.y, s=330, ax=ax, color=color if player_id == focus else style.background,
                      edgecolor=color, linewidth=1.6, zorder=5)
        ax.text(node.x, node.y, label, ha="center", va="center", zorder=6,
                fontsize=11, weight="bold", color=style.background if player_id == focus else style.text)
    return fig


def activity_grid(events, pitch=None):
    pitch = pitch or Pitch(pitch_type="statsbomb")
    located = events.dropna(subset=["x", "y"])
    return pitch.bin_statistic(located["x"], located["y"], statistic="count", bins=(12, 8))


def heatmap_chart(grid, color, maximum):
    style = palette.get()
    fig, ax, pitch = pitch_chart()
    cmap = LinearSegmentedColormap.from_list("event_counts", [style.pitch, color])
    image = pitch.heatmap(grid, ax=ax, cmap=cmap, edgecolors=style.grid, linewidth=0.35,
                          vmin=0, vmax=max(1, maximum), zorder=1)
    color_ax = fig.add_axes((0.36, 0.034, 0.28, 0.017))
    bar = fig.colorbar(image, cax=color_ax, orientation="horizontal", ticks=[0, max(1, maximum)])
    bar.set_ticklabels([number(0), number(max(1, maximum))])
    bar.outline.set_visible(False)
    bar.ax.tick_params(labelsize=10, length=0, colors=style.muted)
    return fig


def pass_map(pass_events, completed_mask, color):
    style = palette.get()
    fig, ax, pitch = pitch_chart()
    for mask, line_color, alpha in ((~completed_mask, style.muted, 0.55), (completed_mask, color, 0.65)):
        visible = pass_events.loc[mask]
        if visible.empty:
            continue
        pitch.lines(visible["x"], visible["y"], visible["end_x"], visible["end_y"],
                    ax=ax, color=line_color, alpha=alpha, lw=1.3, zorder=3)
        pitch.scatter(visible["end_x"], visible["end_y"], ax=ax, s=5, color=line_color, alpha=alpha, zorder=4)
    return fig


def shot_map(shot_events, color):
    fig, ax, pitch = pitch_chart()
    goals = shot_events["shot_outcome"].eq("Goal")
    for is_goal in (False, True):
        group = shot_events.loc[goals.eq(is_goal)]
        if group.empty:
            continue
        sizes = 36 + 540 * group["xg"].fillna(0)
        pitch.scatter(
            group["x"], group["y"], s=sizes, ax=ax, marker="o",
            facecolor=color if is_goal else "none", edgecolor=color, linewidth=1.5, zorder=4 + is_goal,
        )
    missing = shot_events.loc[shot_events["xg"].isna()]
    if not missing.empty:
        pitch.scatter(missing["x"], missing["y"], ax=ax, s=130, marker="x", color=color, zorder=6)
    return fig


def plotly_style(fig, *, height=340):
    style = palette.get()
    # Embed the source mark so Plotly's image download retains attribution.
    if source.get() == "StatsBomb":
        encoded = b64encode(LOGO.read_bytes()).decode("ascii")
        fig.add_layout_image(
            source=f"data:image/png;base64,{encoded}", xref="paper", yref="paper",
            x=1, y=-0.19, sizex=0.18, sizey=0.055, xanchor="right", yanchor="top",
        )
    else:
        fig.add_annotation(
            text=f"Data: {source.get()}", xref="paper", yref="paper",
            x=1, y=-0.25, xanchor="right", showarrow=False, font={"size": 10, "color": style.muted},
        )
    fig.update_layout(
        height=height, separators=".,", margin={"l": 42, "r": 24, "t": 30, "b": 72},
        font={"family": "Arial, sans-serif", "color": style.text, "size": 13},
        paper_bgcolor=style.background, plot_bgcolor=style.background,
        legend={"orientation": "h", "y": 1.04, "x": 0, "yanchor": "bottom", "tracegroupgap": 4},
        hoverlabel={"bgcolor": style.background, "font_color": style.text},
    )
    fig.update_xaxes(gridcolor=style.grid, zerolinecolor=style.grid)
    fig.update_yaxes(gridcolor=style.grid, zerolinecolor=style.grid)
    return fig


def xg_timeline(events, periods, teams, selected_period=None):
    style = palette.get()
    scope = events if selected_period is None else events.loc[events["period"].eq(selected_period)]
    current = list(periods.values()) if selected_period is None else [periods[selected_period]]
    start, end = current[0].start, current[-1].start + current[-1].duration
    all_shots = shots(scope)
    goals = scoring_events(scope, teams)
    fig = go.Figure()
    for team, color in zip(teams, style.teams):
        team_shots = all_shots.loc[all_shots["team"].eq(team)].sort_values(["elapsed", "event_index"])
        if not team_shots.empty and team_shots["xg"].isna().all():
            continue
        running = [0, *team_shots["xg"].fillna(0).cumsum()]
        labels = ["Start", *[football_clock(row.period, row.period_second) for row in team_shots.itertuples()], "End"]
        shot_xg = ["—", *[number(x, 2) if pd.notna(x) else "Unavailable" for x in team_shots["xg"]], "—"]
        fig.add_scatter(
            x=np.array([start, *team_shots["elapsed"], end]) / 60, y=[*running, running[-1]],
            customdata=list(zip(labels, shot_xg)), name=team, mode="lines",
            line={"color": color, "width": 2.6, "shape": "hv", "dash": "solid" if team == teams[0] else "dash"},
            hovertemplate="%{customdata[0]}<br>Cumulative xG %{y:.2f}<br>xG for this shot %{customdata[1]}",
        )
        team_goals = goals.loc[goals["team"].eq(team)]
        if not team_goals.empty:
            shot_clock = pd.MultiIndex.from_frame(team_shots[["elapsed", "event_index"]])
            goal_clock = pd.MultiIndex.from_frame(team_goals[["elapsed", "event_index"]])
            shot_positions = shot_clock.get_indexer(goal_clock, method="pad") + 1
            fig.add_scatter(
                x=team_goals["elapsed"] / 60, y=np.asarray(running)[shot_positions], mode="markers", name=f"{team} goal",
                showlegend=False, marker={"size": 10, "color": color, "line": {"color": style.background, "width": 1.5}},
                customdata=[
                    (football_clock(row.period, row.period_second), row.player or "Goal")
                    if row.type == "Shot" else (football_clock(row.period, row.period_second), "Own goal")
                    for row in team_goals.itertuples()
                ],
                hovertemplate="Goal · %{customdata[0]}<br>%{customdata[1]}<br>Cumulative xG %{y:.2f}",
            )
    for info in current[1:]:
        fig.add_vline(x=info.start / 60, line_width=1, line_dash="dot", line_color="#738782")
    plotly_style(fig)
    fig.update_xaxes(title="Minutes played", range=[start / 60, max(end, start + 60) / 60])
    fig.update_yaxes(title="Cumulative xG", rangemode="tozero", tickformat=".1f")
    return fig


def radar_chart(series):
    style = palette.get()
    axes = list(RADAR_SCALES)
    fig = go.Figure()
    for (label, values), color in zip(series, style.teams):
        raw = np.array([values.get(metric, np.nan) for metric in axes], dtype=float)
        limits = np.array(list(RADAR_SCALES.values()))
        scaled = np.clip(raw / limits * 100, 0, 100)
        fig.add_scatterpolar(
            theta=[axis.replace(" ", "<br>", 1) for axis in (*axes, axes[0])],
            r=np.r_[scaled, scaled[0]],
            customdata=np.r_[raw, raw[0]], mode="lines+markers", name=label,
            line={"color": color, "width": 2}, marker={"size": 5}, connectgaps=False,
            hovertemplate="%{theta}<br>%{customdata:.2f}",
        )
    plotly_style(fig, height=390)
    fig.update_layout(
        margin={"l": 76, "r": 76, "t": 80, "b": 72},
        legend={"orientation": "h", "y": 1.14},
        polar={
            "bgcolor": style.background,
            "radialaxis": {"range": [0, 100], "tickvals": [25, 50, 75, 100],
                            "ticksuffix": "%", "tickfont": {"size": 10}, "gridcolor": style.grid, "linecolor": style.grid},
            "angularaxis": {"gridcolor": style.grid, "linecolor": style.grid, "tickfont": {"size": 11}},
        },
    )
    return fig


def distribution_chart(values, colors):
    fig = go.Figure()
    for team, counts in values.items():
        fig.add_bar(x=counts.index, y=counts.values, marker_color=colors[team], name=team,
                    hovertemplate="%{x}<br>Events %{y}")
    plotly_style(fig, height=285)
    fig.update_layout(barmode="group", bargap=0.45)
    fig.update_yaxes(rangemode="tozero", dtick=1 if max(max(v) for v in values.values()) < 8 else None)
    return fig
