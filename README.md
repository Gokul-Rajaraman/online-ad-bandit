# Online Advertising with Thompson Sampling 👟

A small website that shows two shoe ads next to a browser game and uses Thompson sampling to decide which ads to show. Simulated visitors with known, hidden preferences supply the traffic, so every decision the bandit makes can be scored against the truth.

**Live:** [play the game and watch the ads](https://gokul-rajaraman.github.io/online-ad-bandit/) · [stats page](https://gokul-rajaraman.github.io/online-ad-bandit/stats.html), where the running experiment's estimates, traffic and regret update every few seconds.

## The question

Does a running-shoe ad work better with a photo of the shoe being worn or a photo of the shoe on its own? And what kind of discount banner should go under it?

Each ad is one of ten photos with a "20% OFF" banner added below it. Two things vary:

| Photo type | Banner style |
|---|---|
| Worn on feet | Classic: dark text on white, fades in over 3 s, holds, fades out |
| Shoe only | Classic, static |
| | Neon: fluorescent banner, same fade |
| | Neon flash: fluorescent colors that change every second |

That makes 2 × 4 = 8 arms. The page shows two ads at a time, left and right, and each one stays for 15 seconds. When an arm is chosen, one of its five photos is picked at random, so the bandit learns about the photo type and banner style rather than one particular picture. The pick skips the photos on screen, so a new ad never repeats the photo it replaces or the one beside it.

<p align="center">
  <img src="ads/creatives/wearing_shoe_3__classic_fade.svg" width="180" alt="Worn photo, classic banner">
  <img src="ads/creatives/just_shoe_5__classic_static.svg" width="180" alt="Shoe-only photo, static classic banner">
  <img src="ads/creatives/wearing_shoe_4__neon_fade.svg" width="180" alt="Worn photo, neon banner">
  <img src="ads/creatives/just_shoe_2__neon_flash.svg" width="180" alt="Shoe-only photo, flashing neon banner">
</p>

<p align="center">
  <img src="docs/screenshots/game.png" width="720" alt="The game page: Sole Runner between two ads, with the agent's current estimates below">
</p>
<p align="center">
  <img src="docs/screenshots/stats.png" width="720" alt="The stats page after a five-minute bots run: tiles, leaderboard, posteriors and traffic share">
</p>

## How the bandit works

- **Reward.** An ad earns 1 if it's clicked within 15 seconds of being shown, the time it stays on screen, and 0 otherwise. A click counts the moment it happens; a miss counts when the 15 seconds are up.
- **Posterior.** Each arm's click-through rate has a Beta posterior, starting from a Beta(0.5, 9.5) prior (mean 5%, worth 10 impressions).
- **Choosing ads.** For each request the server draws one sample from each arm's posterior and shows the highest: two for a fresh pair, one when only one slot needs a new ad. Which one goes left is a coin flip.
- **Learning phase.** Every arm is shown 10 times before Thompson sampling may push it aside: an arm with fewer showings takes a slot first. Without it, a good ad that gets no clicks in its first few showings can be starved, because its posterior drops and it is rarely drawn again. This happened once on the live site, when the best ad got no clicks in its first 40 showings. In the simulator, with far more traffic, the learning phase made no measurable difference to regret or to how often the right ad won.
- **Photos.** The photo is picked after the arm, never from the posterior, and every photo of an arm is skipped by the same rule, so each photo stays equally likely on average and the arms are still compared fairly.
- **Position bias.** The simulated visitors click the left slot about 27% more often than the right. Randomizing positions spreads that bias evenly over all arms, so it doesn't change the ranking. The stats page measures it anyway.
- **"Not interested."** Dismissals don't count as negative clicks. They feed a separate guardrail that pauses an arm once it's 95% sure the arm's dismiss rate is above 2%, but never leaves fewer than two arms running. A visitor's dismissed arms go to the back of the line for that visitor, so even someone who dismisses all eight still sees two ads.
- **When to stop.** The experiment is conclusive once the leading arm has 2,000 impressions, every active arm has finished its learning phase, and either it's the best arm with 95% probability, or the most it could be losing to another arm is under 1% (this handles near-ties).
- **Drift.** A discounted variant halves old evidence every 30 minutes, so it notices when an ad's performance changes.

### Simulated visitors

Bots arrive at random, stay for about eight rotations (two minutes), and sometimes come back later as the same user. Each bot has its own click rates, scattered around these population values:

| Banner style | Worn on feet | Shoe only |
|---|---|---|
| Classic fade | 6.4% | 5.0% |
| Classic static | 5.4% | 4.2% |
| Neon fade | 3.6% | 2.8% |
| Neon flash | 1.6% | 1.2% |

A bot clicks after a median of 3 seconds, prefers the left slot, and presses "not interested" only on the single ad it likes least. The bandit never sees these numbers. Only the bots and the regret calculation do.

## Results

These come from the offline simulator, which runs the same code as the server without the network: 50 seeds per policy, one simulated hour each, about 77,000 rotations (155,000 impressions) per run. Regret is the number of clicks lost compared with always showing the best pair, using the bots' true click rates.

| Policy | Clicks lost in an hour | vs. A/B test | Impressions on the four weakest ads |
|---|---|---|---|
| Thompson sampling | 116 ± 39 | 6% | 1.2% |
| Discounted Thompson | 174 ± 47 | 8% | 2.0% |
| Epsilon-greedy (ε = 0.1) | 314 ± 94 | 15% | 3.9% |
| UCB1 | 871 ± 37 | 42% | 13.5% |
| Uniform (A/B test) | 2,076 ± 33 | 100% | 33.6% |

<p align="center"><img src="docs/figures/regret.png" width="720" alt="Cumulative regret for five policies over one simulated hour"></p>

Thompson sampling lost 94% fewer clicks than a uniform A/B test on the same visitors, and it got the answer sooner: a median of 5.8 minutes to a conclusive result, against 10.8 for the A/B test. The stopping rule declared every run conclusive. It named the right best ad (worn photo, classic fading banner) in 247 of 250 runs, including all 50 for Thompson sampling. The three misses (two for discounted Thompson, one for epsilon-greedy) picked the runner-up, the worn photo with the static classic banner, whose true rate is 5.4% against 6.4%.

<p align="center"><img src="docs/figures/allocation.png" width="900" alt="Share of impressions each policy gave each ad"></p>

**Worn beats shoe only.** Every policy is sure that worn photos win with the classic banners, with a posterior probability of 1.00 in both styles. On the neon banners Thompson sampling is much less sure (0.74 and 0.52), because it barely showed those ads. That's the usual trade: a bandit earns more clicks by learning less about the losers. If the weak arms need precise estimates too, a uniform split gets them, at about 15 times the regret.

<p align="center"><img src="docs/figures/photo_type.png" width="820" alt="Estimated and true CTR for worn and shoe-only photos in each banner style"></p>

**The guardrail caught the flashing ads.** Under the uniform split, both neon-flash ads were paused after a median of 3 minutes in every run, and no other ad was ever paused under any policy. Under Thompson sampling it fired in 17 of 50 runs, since the sampler had already cut those ads to 0.3% of impressions. Bots pressed "not interested" 53 times per run on average under Thompson sampling and 118 under the uniform split.

**Position bias showed up and did no harm.** The left slot's measured click rate was 6.16% against 4.85% on the right, a ratio of 1.27, which matches the bias built into the bots. Positions are random, so every arm got the same mix and the ranking was unaffected.

**Discounting handles drift.** In a two-hour run where the shoe-only static ad jumps from 4.2% to 7.5% halfway through, discounted Thompson sampling gave it 40% of the traffic (out of a possible 50%) about 12 minutes after the change. It lost 270 clicks after the change, against 1,102 for standard Thompson sampling, which never got the new best ad above 40%. The price is some extra regret when nothing changes (174 against 116 in the stationary hour).

<p align="center"><img src="docs/figures/drift.png" width="900" alt="Traffic share and regret when one ad's CTR changes halfway"></p>

One ad can fill at most one of the two slots, so 50% is the most traffic a single ad can get. Full tables, including the prior comparison, are in [sim/results/summary.md](sim/results/summary.md).

## System design

```mermaid
flowchart LR
    subgraph Browser["Visitor's browser"]
        P["Page on GitHub Pages<br/>game, two ad slots,<br/>stats charts"]
    end

    subgraph VM["Server: one small VM running Docker Compose"]
        C["Caddy<br/>HTTPS"]
        D["Django API<br/>Thompson sampling, stats, figures"]
        R[("Redis<br/>posteriors, event stream,<br/>open click windows")]
        W["Worker<br/>closes 15 s windows,<br/>updates posteriors, guardrails"]
        G[("Postgres<br/>every impression and click,<br/>snapshots")]
        B["Bot runner<br/>simulated visitors"]
    end

    P -- "get ads, click, dismiss, stats" --> C
    B -- "same API as real visitors" --> C
    C --> D
    D -- "read posteriors,<br/>push events" --> R
    D -- "read history" --> G
    W -- "read events,<br/>update posteriors" --> R
    W -- "write history" --> G

    %% Empty space under the chart, so GitHub's zoom and pan buttons don't cover any box
    SP[" <br/> <br/> <br/> "]
    W ~~~ SP
    style SP fill:none,stroke:none

    classDef web fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
    classDef app fill:#dcfce7,stroke:#15803d,color:#0f172a
    classDef data fill:#fef3c7,stroke:#b45309,color:#0f172a
    classDef sim fill:#f3e8ff,stroke:#7e22ce,color:#0f172a
    class P,C web
    class D,W app
    class R,G data
    class B sim
```

A request for ads only reads the posteriors from Redis, runs the sampler and returns. Everything slow happens in the worker: waiting out each 15-second window, updating the posteriors and writing to Postgres. The worker is the only process that writes posteriors, so two updates can't overwrite each other, and Postgres keeps every event, so the posteriors can be rebuilt if Redis loses them.

All the math lives in a small Python package, `adbandit`, which has no web or database code. The Django API, the worker and the offline simulator import the same functions, so the simulation results describe the code that serves the live site.

Some choices worth explaining:

- **The click window equals the time on screen.** An ad can't be clicked after it rotates away, so waiting longer than 15 seconds gains nothing, and a shorter window would throw away real clicks.
- **Ads are animated SVGs, not GIFs.** A GIF holds 256 colors, which bands photos, and a 15-second photo GIF weighs several MB. Each SVG is 18–110 KB and keeps the photo at full JPEG quality.
- **Each slot keeps its own 15-second clock.** Normally both run out together and the two ads crossfade in the same frame. After a click, only the clicked slot gets a new ad when you come back; the other keeps its ad and the rest of its time. "Not interested" swaps that one ad straight away. While the tab is hidden, the clocks and the server-side click windows both pause, so a visitor isn't counted as ignoring an ad they couldn't see.
- **Several visitors at once.** Each request gets its own random draw, so two people on the site usually see different ads. Only the worker writes to the posteriors, so clicks that arrive at the same moment are applied one after another and none is lost.
- **Experiments can be restarted, restored and deleted.** "New experiment" starts a fresh posterior and archives the old one with all its events and stats. A *live* experiment has no bots, so every click comes from real visitors and moves the posterior visibly. A *bots* experiment lets the bots build the posterior first. Any archived experiment can be viewed, made active again or deleted. Every impression carries its experiment's id, so switching mid-rotation never mixes data. These controls need an admin key, so visitors can watch and click but can't reset the demo.
- **Clicking an ad opens a new tab** that says it's a demo ad, so the page with the game and the ads keeps running.
- **Bots only run on demand,** for up to 15 minutes at a time. They're a separate process that visits through the same public API as a browser, using the same bot model as the offline simulator. The rest of the time the free-tier server is idle, and only real visitors' clicks feed the active experiment.
- **One admin key guards the controls.** It's a 256-bit random string kept in the server's environment, sent in a header over HTTPS and compared in constant time. The stats page holds it only for the life of the tab. Details in [section 12.5 of the design](docs/DESIGN.md#125-the-admin-key).

The full design, including the data model, failure handling and the personalization layer planned next, is in [docs/DESIGN.md](docs/DESIGN.md).

## Roadmap

- [x] Bandit core: policies, posteriors, attribution window, guardrail, stopping rule
- [x] Event-driven offline simulator and result figures
- [x] Ad creatives and catalog
- [x] Ad slots with per-slot clocks, browser-tested, and the demo-ad landing page
- [x] Django API, Redis, Postgres and the worker, with tests against real Postgres and Redis
- [x] Game page (Sole Runner) wired to the API, with a live "what the ad allocation agent believes" panel
- [x] Live bot runner, checked against the offline simulator
- [x] Stats page with experiment history (new live or bots experiment, view, make active, delete) and a saved run for when the server is down
- [x] Deployment files: one Docker image, `compose.prod.yml` with Caddy for HTTPS, CI and Pages workflows, tested locally end to end
- [x] Put it online: GitHub Pages frontend, API on an Azure for Students VM ([docs/DEPLOY.md](docs/DEPLOY.md))
- [x] Learning phase of 10 showings per ad, and no repeated photo on screen
- [ ] Personalization by visitor segment, with a hierarchical prior

## Running it

You need Python 3.12 or newer. Docker is only needed for the backend.

```bash
python -m venv .venv
.venv/Scripts/activate          # on macOS or Linux: source .venv/bin/activate
pip install -e ".[sim,backend,dev]"

docker compose up -d            # Postgres and Redis for the backend
pytest                          # unit, simulation and API tests
python -m sim.run --seeds 50    # offline experiments, a few minutes on 8 cores
python -m sim.plot              # figures in docs/figures, table in sim/results/summary.md
python -m sim.reference         # the saved run the stats page shows when the API is down
python ads/generate.py          # rebuild the 40 ad creatives from ads/photos
```

To run the backend locally:

```bash
cd backend
python manage.py migrate
python manage.py load_catalog
python manage.py new_experiment "First run" --kind live
python manage.py runserver      # the API on http://127.0.0.1:8000
python manage.py run_worker     # in a second terminal
```

Bots, from the repo root in a third terminal:

```bash
python -m bots_runner --minutes 2 --rate fast   # run now against http://127.0.0.1:8000
python -m bots_runner --serve                   # or wait for runs started with the admin key
```

Admin actions locally use the dev key:

```bash
curl -X POST localhost:8000/api/experiments -H "X-Admin-Key: dev-admin-key" \
     -H "Content-Type: application/json" -d '{"name": "Demo", "kind": "bots", "scenario": "demo"}'
curl -X POST localhost:8000/api/bots -H "X-Admin-Key: dev-admin-key" \
     -H "Content-Type: application/json" -d '{"minutes": 5, "rate": "fast"}'
```

Then serve the repo with `python -m http.server 8080` and open `http://localhost:8080/web/index.html` to play and click ads against your local API. `http://localhost:8080/web/stats.html` shows the stats; its Admin button takes the dev key, `dev-admin-key`, and does everything the curl commands above do.

With the same static server, `http://localhost:8080/web/rotation-demo.html` shows the ad rotation on its own. That preview picks ads at random; on the live site the API chooses them.

To run it on a server, see [docs/DEPLOY.md](docs/DEPLOY.md): one `docker compose -f compose.prod.yml up -d --build` on a small Azure VM, and GitHub Pages for the site.

## Repository layout

```
adbandit/   bandit math, bot model, scenarios and the event-driven simulator
backend/    Django API, Redis scripts, the worker and experiment management
bots_runner/ bots that visit the API, on demand
deploy/     Caddyfile and the API's start script, used by compose.prod.yml and the Dockerfile
ads/        photos, the creative generator, 40 SVG creatives and the catalog
sim/        offline experiments and figures
web/        static site: the game page, the stats page, ad slots and the API client
tests/      unit tests, short simulation tests and API tests
docs/       design document, deployment guide, figures and screenshots
```

## Credits

Shoe photos are from [Unsplash](https://unsplash.com) and used under the Unsplash License; see [ads/photos/CREDITS.md](ads/photos/CREDITS.md). Some show real brands' logos. This project isn't affiliated with any of them, and the banners are demo graphics, not real offers.
