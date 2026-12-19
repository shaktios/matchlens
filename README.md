# MatchLens

MatchLens shows how teams and players performed in a football match.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/matchlens-dark.png">
  <img src="assets/matchlens-light.png" alt="Spain vs Costa Rica at the 2022 World Cup. Pass heatmaps, cumulative xG and team statistics.">
</picture>

## Features

- Pick a match, then focus on a team, player or half.
- Compare passing networks before and after substitutions.
- Map a player’s passes or see where a team took its shots.
- Follow each team’s expected goals (xG) shot by shot.
- Compare players using match totals or stats per 90 minutes.

## Run locally

The app uses Python 3.13, Streamlit, pandas, NumPy, Matplotlib, mplsoccer, Plotly and StatsBombPy.
Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then run these commands in the MatchLens folder.

```sh
uv sync --locked
uv run --locked streamlit run main.py
```

Open [localhost:8501](http://localhost:8501).

## Deploy on Render

Connect the repo in **New → Blueprint** and select `main`. [render.yaml](render.yaml) sets up a free Python web service and the custom domain. [Render Blueprint guide](https://render.com/docs/infrastructure-as-code)

In the DNS settings for `shaktios.no`, add a CNAME named `matchlens` pointing to the exact `onrender.com` hostname shown for your service. Then verify `matchlens.shaktios.no` in Render under **Settings → Custom Domains**. Render provisions HTTPS after verification. [Render custom domain guide](https://render.com/docs/custom-domains)

The free service sleeps after 15 minutes of inactivity. The first visit after that can take about a minute. [Render free-instance limits](https://render.com/docs/free)

## Match data

[StatsBomb Open Data](https://github.com/hudl/open-data) provides events and line-ups for selected matches, including the ones in the screenshots and tests. If you publish analysis using this data, credit StatsBomb and include its [logo](assets/statsbomb.png). See the [licence](https://github.com/hudl/open-data/blob/master/LICENSE.pdf).

You can also upload a UTF-8 CSV or JSON file for one match (up to 8 MB on Render or 20 MB locally, with a 20,000-event limit).

- Upload StatsBomb JSON directly, or use one row per event in CSV or flat JSON. Each row needs `team`, `type`, `period` and `period_second` (seconds since the period started).
- Use StatsBomb’s 120 × 80 coordinates, with both teams attacking to the right. Pass maps need the start, end and outcome of each pass. Passing networks also need names and IDs for both players.

Heatmaps show where passes, ball receipts, carries and shots happened. Shootouts don’t count towards match stats. To calculate minutes played, MatchLens needs the starting line-ups, substitutions and the time each half ended.

A dash means a stat is missing. If any shots are missing xG, the timeline shows how many it left out.
