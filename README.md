# MatchLens

MatchLens is a Streamlit application for coaches, performance analysts, and scouts. It supports StatsBomb Open Data, Norwegian fixtures and results, and one-match event uploads from clubs.

## Run locally

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and run these commands from the repository root. The project targets Python 3.13, and `uv.lock` pins the application and test dependencies.

```sh
uv sync --locked
uv run --locked streamlit run main.py
```

Open [MatchLens on localhost](http://localhost:8501). Public providers need an internet connection. Club event uploads work without a connection to a data provider. The sidebar defaults to Norwegian Bokmål. Choose English under **Språk / Language**. Choose **System**, **Light** or **Dark** in Streamlit’s top-right app menu. The system setting follows the browser preference on entry where supported. Streamlit’s own menu and uploader controls may still show English.

```sh
uv run --locked pytest
```

Tests run offline against a field-trimmed copy of the 2022 World Cup final and an excerpt from OpenFootball’s 2025 men’s cup file. Tests cover calculations, provider parsing and caching, upload validation and availability, and Bokmål formatting. [Source events](https://github.com/statsbomb/open-data/blob/master/data/events/3869685.json)

## Analysis views

| View | What it shows |
| --- | --- |
| Overview | Match result and scorers, team comparison, cumulative xG, and event activity. |
| Passing | Completed-pass networks, lineup periods, connection counts, and activity heatmaps. |
| Shots & xG | Shot locations, outcomes and xG, both teams’ cumulative xG, and the shot log. |
| Player Analysis | Individual stats, optional two-player comparison, totals and per-90 rates, a radar, and event activity. |
| Team Analysis | Team metrics, pass trajectories, final-third entries by lane, and shot outcome distribution. |

Select the competition, season and match in the sidebar. **Half** applies to analysis views and player-minute denominators. Extra-time halves are selectable when present. **Team** and **Player** focus maps and networks. Player Analysis uses the sidebar player as its starting selection and permits comparison with either side. Side-by-side team totals and xG timelines always show both teams for the selected period. The score and scorer summary represent the whole match.

## Architecture

| File | Responsibility |
| --- | --- |
| `main.py` and `matchlens/ui.py` | Streamlit entry point, match selection, filters and analysis views. |
| `matchlens/providers.py` | Basic match provider contract, optional event provider contract, Norwegian result adapter, and event capability checks. |
| `matchlens/data.py` | Public StatsBombPy requests, 24-hour Streamlit caches, and shared event normalization. |
| `matchlens/imports.py` | CSV and JSON validation and conversion for private match uploads. |
| `matchlens/i18n.py` | Bokmål strings and locale-specific date and number formatting. |
| `matchlens/appearance.py` | Keeps server-rendered chart palettes in sync with the browser’s active Streamlit theme. |
| `matchlens/analysis.py` | Match clock, lineup windows, minutes, event selection and metric calculations using Pandas and NumPy. |
| `matchlens/charts.py` | mplsoccer pitches and Plotly timelines, radars and distributions. |
| `tests/` | Offline tests for calculations, providers, uploads and localization. |

## Methodology

| Metric or chart | Definition |
| --- | --- |
| Score | Home and away scores published in the match metadata. When penalty kicks are available, the shootout result appears separately. Match statistics use regulation and extra-time events. |
| Minutes | Seconds in the recorded starting lineup or on-field substitution spells, including stoppage time and extra time when applicable. Red cards, second yellows and permanent departures end a spell. Temporary injury absences remain part of the player's minutes. A missing end marker falls back to the nominal period length or latest event, whichever is later. Unknown starting lineups yield unavailable minutes. |
| Passes and completion | Pass attempts include restarts. A missing pass outcome, or an explicit successful outcome, counts as completed. Completion percentage divides completions by attempts. It is undefined at zero attempts. |
| Progressive passes | A completed non-restart pass whose endpoint is at least 10 StatsBomb coordinate units closer to the centre of the opposition goal at (120, 40), using Euclidean distance. |
| Passing networks | Completed passes with known passer, recipient and start/end coordinates. The app uses StatsBomb event indices to separate lineup windows and checks that both players were active during each exchange when lineup evidence is available. Links combine both directions, and thickness increases with pass count up to a visual cap. Node positions average outgoing origins and incoming endpoints. |
| Event heatmaps | Counts of pass, ball receipt, carry or shot event locations on a fixed 12 × 8 grid. Side-by-side plots share a count scale. Heatmaps represent the locations of logged actions. Off-ball movement and continuous player positions are unavailable. |
| Shots and xG | Shots come from StatsBomb Shot events, and xG sums the provider's `shot.statsbomb_xg` values. Samples with missing xG still count as shots. The total sums available values and is unavailable when every shot in a nonempty sample lacks xG. Shot dots grow with available xG. |
| xG timeline and goals | Cumulative xG is a step curve ordered by event time with event index breaking ties. Each period starts at the previous period’s elapsed end, so stoppage time cannot overlap the next half. The hover label uses the football clock. Goals sit at their actual event timestamps. Own goals can appear as timeline markers without adding xG. A half filter restarts the cumulative total at zero for that half. |
| Shots on target | Shots recorded as Goal, Saved, or Saved To Post. Shot goals count goals from Shot events. |
| Shot assists | Passes with a StatsBomb shot assist, goal assist or assisted-shot ID. A pass is counted once. |
| Successful dribbles | Dribble events recorded as Complete. |
| Final-third pass entries | Completed passes that start before x=80 and finish at x≥80, split into equal-width left, centre and right lanes in the team's attacking direction. |
| Per 90 and radar | Volume metrics are multiplied by 90 and divided by minutes in the selected period. Minutes and pass completion percentage keep their original units. Per-90 values are unavailable at zero or unknown minutes. Radar axes use the fixed maxima listed in the UI for both players and all matches. The plot clips values above the axis maximum while the table reports the measured values. |

## Norwegian data coverage

The free Norwegian provider reads OpenFootball’s historical, CC0/public-domain JSON files. It requires no credentials and caches downloads for 24 hours. The catalog reflects verified files, with gaps visible in the app. Fixtures can be present with a blank score when the source lacks a result. The feed supplies dates, opponents, rounds and recorded results. It supplies neither official standings nor lineups, pass or shot events, coordinates, or xG. [OpenFootball files](https://openfootball.github.io/europe/index.html) · [License](https://github.com/openfootball/europe/blob/master/LICENSE.md)

| Competition | Integrated free coverage | Other public reference |
| --- | --- | --- |
| Eliteserien | OpenFootball fixtures/results for 2023–2025. Files may be incomplete. | NFF directory and Football-Data.co.uk historical Eliteserien CSV. |
| OBOS-ligaen | OpenFootball 2025 archive. Many fixtures lack results in the published file. | NFF directory. |
| PostNord-ligaen (2. divisjon) | No verified reusable feed integrated. | NFF directory by division and group. |
| Norsk Tipping-ligaen (3. divisjon) | No verified reusable feed integrated. | NFF directory by division and group. |
| 4. divisjon and lower regional divisions | No verified reusable feed integrated. | NFF directory by district, division and group. |
| Toppserien | No verified reusable feed integrated. | NFF Toppserien and the tournament directory. |
| Women’s 1. divisjon | No verified reusable feed integrated. | NFF tournament directory. |
| NM men | OpenFootball 2025 archive, with coverage through round three in the verified file. | NFF tournament directory for the complete cup. |
| NM women | No verified reusable feed integrated. | NFF tournament directory. |

NFF’s public pages can be viewed without credentials. Its underlying FIKS/EPS API requires a username and password and is generally restricted to approved partners. NFF directs clubs to Fotballdata.no and media organizations to NTB Sportsdata for licensed access. MatchLens links to NFF rather than scraping its site or calling restricted endpoints. [NFF tournament directory](https://www.fotball.no/turneringer/) · [NFF data access](https://www.fotball.no/klubb-og-leder/fiks-info-og-support/eps-tilgang/) · [EPS](https://eps.fotball.no/) · [Fotballdata.no](https://www.fotballdata.no/) · [NTB Sportsdata](https://www.ntb.no/sport/sportsdata)

Football-Data.co.uk limits its free files to the uses described in its fair-use terms. RSSSF Norway is valuable for archive research and allows private, non-commercial copying with attribution while requiring written permission for commercial use. Neither is wired into MatchLens. No unrestricted event feed with passes, coordinates and xG was verified for the listed Norwegian competitions. [Football-Data.co.uk fair-use terms](https://football-data.co.uk/contact.php) · [RSSSF Norway terms](https://rsssf.no/) · [RSSSF archive](https://rsssf.no/archive.html)

## Import club event data

Select **Upload club events** and upload one UTF-8 file (up to 20 MB) containing recorded events for two teams. Uploads stay in the current app session and do not enter the shared provider cache. Use files you are permitted to process and share.

- **CSV or flat JSON** uses the same fields below. A flat JSON file may be a bare event array or a top-level object with an `events` array and an optional `match` object.
- **StatsBomb-style JSON** accepts the original event array or the same wrapper. The native schema uses `index`, period-relative `timestamp`, and nested event attributes. The provider’s convention that an absent pass outcome means completed applies to this native format.
- The optional JSON `match` object accepts ISO `match_date`, `home_team`, `away_team`, `home_score` and `away_score`. The app uses a home-team selector when those names are absent and leaves the score and date blank when no metadata supplies them.

| Flat field | Meaning |
| --- | --- |
| `team`, `type`, `period`, `period_second` | Required. Use case-sensitive event types, e.g. `Pass`, `Ball Receipt*`, `Carry`, `Shot`, `Dribble`, `Starting XI`, `Half End`, `Substitution`. Period 1 and 2 are regulation, 3 and 4 extra time, and 5 the shootout. Seconds reset each period. |
| `event_index` | Optional unique positive integer. Rows supply the sequence when this field is blank. |
| `player_id`, `player`; `recipient_id`, `recipient` | Supply stable positive integer IDs and names together. Pass networks require passer and recipient identities. |
| `x`, `y`; `end_x`, `end_y` | Optional paired coordinates, already in StatsBomb’s 120 × 80 convention. Attacks move toward x=120 and the attacking left is near y=0. Convert from any other coordinate system before uploading. |
| `outcome`, `pass_type`, `shot_type` | Optional provider event outcomes and details. Use StatsBomb-style values, e.g. pass `Complete` or `Incomplete`, shot `Goal` or `Saved`, dribble `Complete`. Record the pass type (e.g. `Regular Play` or `Corner`) for progression metrics. Blank flat pass outcomes are unknown. |
| `xg`, `shot_assist` | Recorded shot xG in [0, 1] and a recorded pass assist flag (`true`/`false` or `1`/`0`). Leave unsupported fields blank. |
| `replacement_id`, `replacement` | Incoming player details on a `Substitution` row. The row’s `player_id` and `player` are the outgoing player. |

For CSV starting lineups, include one `Starting XI` row in period 1 for each of the eleven starters on a team. Imported minutes and lineup periods require the starting XI and `Half End` events for every included playing period. Include all substitutions and permanent personnel changes in the native event format for accurate minutes. Uploads should cover all events of each supplied type for both teams. Feature checks can detect missing fields and event types, but cannot establish that a provider recorded every action.

Map views require actual coordinates. The xG curve requires supplied xG and flags missing values. Unsupported statistics show a dash. Fixture-only matches keep the results view without offering event analysis.

## Data, attribution and limitations

![StatsBomb logo](assets/statsbomb.png)

Data provided by **StatsBomb Open Data** through StatsBombPy's public endpoints. For the StatsBomb provider, the application includes its brand mark in the sidebar and on exported charts. Club uploads are credited as club data. When importing a third-party export, retain any attribution required by that source before publishing. The bundled mark is the StatsBomb Media Pack colour icon lockup. [Open Data and attribution](https://github.com/statsbomb/open-data) · [Data specifications](https://github.com/statsbomb/open-data/tree/master/doc) · [Public Data License](https://github.com/statsbomb/open-data/blob/master/LICENSE.pdf) · [Media Pack](https://statsbomb.com/media-pack/) · [StatsBombPy](https://github.com/statsbomb/statsbombpy)

The public catalog covers selected competitions and matches, and historical files vary in event detail. Charts use available coordinates, recipients and timestamps. Short appearances can inflate per-90 rates. Passing networks summarize a selection’s event locations and pairwise connections. They cannot establish formation, off-ball intent or tactical causality. MatchLens analyzes events from one match at a time.
