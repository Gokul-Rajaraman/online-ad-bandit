# Thompson-sampling ad allocation: system design

Status: draft, 2026-12-14. Scope for the first build is the vanilla global bandit (sections 1–13). The demographic personalization layer (section 14) is designed here but gets built only after the vanilla version is tested.

## 1. Goal

A small website shows two ads at a time next to a browser game. The ads are for running shoes and come in eight variants (arms): two kinds of photo times four styles of discount banner. A Thompson-sampling bandit decides which two arms to show every 15 seconds, learns from clicks, and moves traffic away from weak arms while the experiment runs.

Simulated users (bots) generate nearly all of the traffic. Each bot clicks according to a ground-truth click model that the bandit never sees. Because we know the ground truth, we can measure regret exactly and compare Thompson sampling against a plain A/B test (uniform allocation) and other baselines on the same traffic.

The project should demonstrate:

1. Thompson sampling finds the best ads and spends fewer impressions on bad ones than uniform allocation does, measured as regret against the ground truth.
2. A defensible stopping rule says when the experiment is conclusive.
3. A "not interested" guardrail pauses ads that users actively dislike.
4. The posterior updates from delayed click feedback through an event pipeline, off the request path.
5. A discounted variant recovers when the ground truth drifts mid-experiment.
6. The left/right position bias in the bots is visible on the stats page and doesn't distort the ranking, because ad positions are randomized.
7. The experiment answers a concrete question: do photos of the shoe being worn beat photos of the shoe alone, and which banner style works best?

## 2. Architecture

### 2.1 Overview

The frontend is static files on GitHub Pages. Everything that computes something runs in Python on one small server, as Docker containers started by Docker Compose. The same Compose file runs on a laptop during development.

```mermaid
flowchart TB
    subgraph Browser["Visitor's browser"]
        P["Page from GitHub Pages<br/>game, two ad slots, stats charts (HTML + JS)"]
    end

    subgraph VM["Server: one small VM running Docker Compose"]
        C["Caddy<br/>HTTPS, reverse proxy"]
        D["Django API<br/>Thompson sampling, stats, figures"]
        R[("Redis<br/>posteriors, event stream,<br/>pending clicks, stats cache")]
        W["Worker<br/>15 s click window, posterior updates,<br/>guardrails, stopping rule"]
        G[("Postgres<br/>catalog, every event,<br/>snapshots")]
        B["Bot runner<br/>simulated visitors"]
    end

    P -- "HTTPS: get ads, click, dismiss, stats" --> C
    C --> D
    B -- "same HTTP API as real visitors" --> C
    D -- "read posteriors, push events" --> R
    R -- "events" --> W
    W -- "update posteriors" --> R
    W -- "batch insert events, snapshots" --> G
    D -- "read history for stats" --> G

    classDef web fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
    classDef app fill:#dcfce7,stroke:#15803d,color:#0f172a
    classDef data fill:#fef3c7,stroke:#b45309,color:#0f172a
    classDef sim fill:#f3e8ff,stroke:#7e22ce,color:#0f172a
    class P,C web
    class D,W app
    class R,G data
    class B sim
```

| Component | Job | Why it exists |
|---|---|---|
| GitHub Pages | Serves the HTML, JavaScript, game assets and ad images | Free, fast static hosting. It can't run code, so it only holds files. |
| Caddy | Terminates HTTPS and forwards requests to Django | A page served over HTTPS may only call an HTTPS API. Caddy gets and renews the certificate on its own. |
| Django | Answers requests: picks two ads, records clicks and dismissals, builds stats and figure data | The request handler. Django adds an ORM, migrations and an admin panel for browsing the data. |
| Redis | Holds the posteriors, the event stream, the impressions still inside their click window, and a short-lived stats cache | Every ad request reads the posteriors, so they need to sit in memory where reads take well under a millisecond. |
| Worker | Reads events, closes click windows, updates posteriors, runs the guardrail and stopping rule, writes to Postgres | Keeps slow work out of the request. It's also the only process that writes posteriors, so two updates can never overwrite each other. |
| Postgres | Permanent record: catalog, experiments, every impression, click and dismissal, snapshots | Redis is memory and can lose data on a restart. Postgres keeps the full history, and the posteriors can be rebuilt from it. |
| Bot runner | Simulated visitors with a hidden ground truth | Supplies traffic with known answers, so regret can be measured. It uses the public API, just like a browser. |

### 2.2 Where the Python code lives

The bandit math doesn't live inside Django. It's in a plain Python package, `adbandit`, that depends only on numpy and scipy. Django, the worker and the offline simulator all import it:

```
adbandit/          # pure Python + numpy, no Django, no I/O
  policies.py      # Thompson, discounted Thompson, uniform, epsilon-greedy, UCB1
  posterior.py     # Beta updates, discounting, P(best), value remaining
  attribution.py   # click-window rules, late clicks
  guardrails.py    # dismiss-rate guardrail, stopping rule
  bots.py          # ground-truth click model, sessions, position bias, click delays
  stats.py         # leaderboard, regret, position-bias estimate, click-delay histogram
  figures.py       # Plotly figure dicts built in Python
  store.py         # Store protocol + MemoryStore (for tests and the simulator)
backend/           # Django project
  ads/             # models, admin, API views, RedisStore
  ads/management/commands/run_worker.py
bots_runner/       # HTTP bot client (httpx)
sim/               # offline simulator + matplotlib figures for the README
web/               # static site for GitHub Pages
deploy/            # docker-compose.yml, Caddyfile, server setup notes
```

This split has two benefits. The math can be tested in milliseconds without starting Redis or Postgres, and the offline simulator runs the exact functions the live server uses, so the plots in the README describe the deployed system.

The JavaScript draws the game, shows the two ads it receives, sends click and dismiss events, and renders the figures that Python built. It doesn't choose ads or compute any statistic.

### 2.3 One request, step by step

What happens when a page asks for ads:

```
browser ──POST /api/slots──► Caddy ──► Django
                                        │ 1. read the counts for every arm  ◄── Redis
                                        │ 2. adbandit: sample, take the top 1 or 2, random left/right
                                        │ 3. in one Redis transaction: save each impression,
                                        │    add it to `pending` (deadline = now + 15 s),
                                        │    push an "impression" event   ──► Redis
browser ◄──── ads + impression ids ─────┘

worker (loops continuously, at least once a second)
   │ 4. read new events from the stream and save them to Postgres
   │ 5. counted click → α + 1, dismissal → dismiss count + 1
   │ 6. close windows whose 15 s are up: no click → β + 1
   └ 7. every 10 s, run the dismiss-rate guardrail
```

Steps 1–3 are all the request waits for: two Redis round-trips and some numpy. The target is p99 under 20 ms on the server. On a Windows laptop with Django's development server, measured with curl, the median is 24 ms and p99 39 ms.

**Why each step is safe when things happen at once.** A click, a dismissal, a pause and a window closing all change the same impression. Each of these runs as a short Lua script inside Redis, which runs one script at a time from start to finish. So if a click and the window's deadline arrive in the same millisecond, exactly one of them decides the outcome and the other sees it. The worker saves events to Postgres in a way that ignores repeats, and moves its place in the stream in the same Redis transaction as the counts. If it crashes halfway, it repeats the batch without counting anything twice.

The page also calls `/api/pause` and `/api/resume` when its tab is hidden and shown again, and `/api/leave` when it closes (section 4.4). Clicks go through `/c/{impression_id}` and dismissals through `/api/dismiss`. These only change the impression and push an event; the worker does the rest.

### 2.4 What would change at real scale

This is the same shape a real ad system uses, just with one copy of each piece. At larger scale, Django would run as many replicas behind a load balancer, Redis would get a replica or move to a managed service, the event stream would likely become Kafka, and Postgres would get a read replica for the stats queries. None of the code in `adbandit` would change.

## 3. Ads

### 3.1 Arms

Each ad is a photo of a running shoe with a discount banner added underneath. Two things vary:

| Factor | Levels |
|---|---|
| Photo type | **Worn on feet** (legs of a person wearing the shoe), **Shoe only** |
| Banner style | **Classic fade**: "20% OFF" in dark text on a white banner, fading in over the first 3 s, holding, then fading out over the last 3 s of a 15 s loop<br>**Classic static**: the same banner with no animation<br>**Neon fade**: the same fade timing on a fluorescent green banner with glowing magenta text<br>**Neon flash**: fluorescent banner and text that switch to new colors every second |

The 2 × 4 combinations give 8 arms. All four banners carry the same words ("20% OFF", "Running shoes · this week only"), so the experiment measures the visual style and nothing else.

### 3.2 Creatives

The photos are 10 images from Unsplash, five of each photo type, in `ads/photos/` as 1200 px copies (the full-size originals stay out of git). Photo credits go in `ads/photos/CREDITS.md`.

`ads/generate.py` builds the creatives:

- It resizes each photo to 480 px wide and embeds it, unedited, as a JPEG inside an SVG file.
- It draws a 140 px banner below the photo in one of the four styles. The animations are CSS inside the SVG, so they play in a plain `<img>` tag and loop every 15 s, the time each ad stays on screen.
- Every banner carries a small "DEMO AD · NOT A REAL OFFER" tag. Some photos show real brand logos, so the banners never name a brand.
- It writes `ads/catalog.json` (the 8 arms and their creatives) and `ads/preview.html` (all 40 creatives on one page).

That makes 10 photos × 4 styles = 40 creatives, each 18–110 KB.

SVG is used instead of GIF because a GIF holds only 256 colors, which bands photos badly, and a 15-second photo GIF would weigh several MB. In the SVG the photo keeps full JPEG quality and only the banner animates.

**Choosing a creative.** The bandit chooses arms, not individual photos. When an arm is picked, the server shows one of that arm's five creatives at random, skipping any photo on screen: the page sends the photos it is showing (the one being replaced and the one beside it), so a slot never repeats its last photo and the two slots never show the same photo. The rule never looks at the posterior and treats every photo of an arm alike, so on average each photo is still shown equally often and the arms are compared fairly. A test checks this over 20,000 refills. The posterior therefore describes "worn photo with a classic fading banner" as a class. The bots react to the arm, not to the specific photo, which is a simplification: real visitors would like some photos more than others.

### 3.3 Links

Each ad opens in a new tab, so the game page keeps running and keeps rotating ads. The link goes to `/c/{impression_id}` on the API, which logs the click and redirects to `demo-ad.html` on GitHub Pages. That page says "This is just a demo ad" and which ad was clicked.

While the visitor is on the new tab, the game tab is hidden and both slot clocks stop. When they come back, only the clicked slot gets a new ad. The other slot keeps the ad it had and finishes the rest of its 15 s, then rotates on its own. Section 12.1 has the details.

### 3.4 Do ads change over time?

The catalog stays fixed for the length of an experiment, so every arm is comparable from start to finish. Two kinds of change are supported on purpose:

- **Adding an arm mid-experiment.** It starts at the prior, and its wide posterior gets it explored without any special handling. This is the arm-level cold-start test.
- **Ground-truth drift.** This happens on the bot side, not in the catalog. A scenario can change an arm's true CTR at a set time (section 9).

## 4. Reward model

### 4.1 Definitions

- A **rotation** is one ad's 15 s turn in one slot. The two slots usually rotate together, so the page asks for a pair. After a click or a dismissal, one slot can get out of step with the other, and the page then asks for a single ad.
- An **impression** is one ad shown in one slot for one rotation.
- The **reward** is r = 1 if the impression gets a click within W = 15 s of being served, and r = 0 otherwise.
- θ_a is the probability that arm a gets clicked when shown, averaged over positions (section 6).

### 4.2 Posterior

Each arm has a Beta posterior over θ_a:

```
prior:      θ_a ~ Beta(α0, β0)
posterior:  θ_a ~ Beta(α0 + S_a, β0 + F_a)
```

S_a counts clicked impressions and F_a counts unclicked ones. A click counts as soon as it arrives; a no-click counts when the window closes (section 4.4).

**Prior choice.** The default is a weakly informative prior centered on a typical display-ad CTR: Beta(0.5, 9.5), with mean 5% and strength 10 pseudo-impressions. Beta(1, 1) is the ablation. With CTRs in the low single digits, Beta(1, 1) behaves as if every arm has a 50% CTR at the start, so the first few hundred impressions spread out almost uniformly. The informative prior gets through that phase faster without ruling anything out. The offline simulator reports both.

### 4.3 Choosing ads

A request names the slots it wants filled, `sides = [left, right]` or just one side, and the arm still showing in the other slot, if any.

1. Read (α_a, β_a) for every active arm of the active experiment, in one `HGETALL`.
2. Draw one sample θ̃_a ~ Beta(α_a, β_a) per arm.
3. Put arms this user dismissed, and the arm already showing in the other slot, at the back of the line (section 7.3). They're used only if there aren't enough other arms.
4. **Learning phase.** Any active arm shown fewer than 10 times (counting ads still in their window) takes a slot first, least shown first. A visitor's dismissed arms are never forced this way.
5. Fill the remaining slots with the arms with the largest θ̃_a. For a pair this is multiple-play Thompson sampling, and it can't put the same ad in both slots.
6. For a pair, pick left/right at random with probability ½ each. A single-slot request goes to the slot that asked, which is random enough: which slot gets clicked or dismissed doesn't depend on the arm the bandit picks next.
7. Return the ads with fresh `impression_id`s, and push one `impression` event per ad to the Redis stream with the sampled θ̃, the position, the policy and the experiment.

The page never ends up with an empty slot. Even a visitor who has dismissed every arm still gets two ads, and the guardrail never pauses so many arms that fewer than two remain (section 7.1).

**Why a learning phase.** Thompson sampling can starve a good arm that starts badly. On the live site the best ad (true rate 8.7%) got no clicks in its first 42 showings, which happens about 2% of the time. Its posterior mean fell to 1%, it was then drawn less than 1% of the time, and so it rarely got the clicks it needed to recover. Ten guaranteed showings per arm cost about 80 showings at the start of an experiment.

In the simulator (100 one-hour runs of the demo scenario each, with and without the learning phase) it made no measurable difference: regret 126 against 125 clicks lost, a conclusive result after a median of 4.3 minutes in both, and 99 of 100 runs named the right ad in both. With 150,000 showings an hour, an unlucky ad recovers by itself within minutes; the learning phase matters on a quiet live site, where recovery takes far longer. Ten showings is a light guard: an ad with an 8.7% click rate still gets no clicks in 10 showings about 40% of the time.

### 4.4 Attribution window

- The worker adds every impression to a Redis sorted set `pending`, scored by its deadline, `served_at + W`.
- **A click inside the window is final, so it counts at once:** the worker adds 1 to that arm's α as soon as it reads the click event. A later click is stored as a **late click** and changes nothing, and the stats page counts late clicks separately.
- **"No click" can only be known when the window closes.** Each tick (1 s), the worker pops every impression whose deadline has passed without a click, including dismissed ones, and adds 1 to that arm's β.

Crediting clicks immediately makes the live demo responsive. When you click an ad, the next pair, drawn at most 15 s later, already includes that click.

**Why 15 s.** Each pair of ads is on screen for exactly 15 s, and a click is impossible once the ad has rotated away, so the window covers the whole time an ad can be clicked. Bots click after a median of 3 s, and about 2% of the clicks they intend would come after the rotation and never happen. On the live server a click can still arrive a moment after its window closes because of network delay, so late clicks are logged and counted separately instead of being assumed away. The stats page shows the click-delay histogram with the 15 s cutoff marked.

**Pausing a window.** A hidden tab can't be clicked, so its open windows shouldn't run out while the visitor is away. When the page is hidden it calls `/api/pause`. The server removes those impressions from `pending` and stores each one's remaining time. When the page is visible again it calls `/api/resume`, and the server puts them back with deadline = now + remaining. If the page is closed, `/api/leave` (sent with `navigator.sendBeacon`, which still works while a page unloads) closes the windows right away as no-clicks. A window paused for more than 10 minutes is closed as a no-click too, so an abandoned tab can't hold an impression open forever. The clicked impression is already closed, so pausing doesn't touch it.

**Delayed feedback.** Each posterior lags reality by up to 15 s plus one tick. A pair's window closes at the same moment the page asks for the next pair, so each new pair is drawn from a posterior that includes nearly every click up to the previous rotation. Thompson sampling copes with this well because the randomness in its draws keeps it exploring while updates are pending. The stats page reports how many impressions are pending at any time.

### 4.5 Idempotency

Clicks and dismissals are keyed by `impression_id`. A second click on the same impression is logged but never counts twice. Every timestamp comes from the server, so a client can't move a click into the window. A click, dismissal or pause is accepted only from the user the impression was served to.

### 4.6 Several visitors at once

Two people on the site at the same moment are two independent requests, and each gets its own Thompson draw. They usually see different pairs, which is how Thompson sampling should behave: the randomness in the draws spreads traffic across the arms the posterior is unsure about.

- **No shared draw.** Each API process seeds its random generator from the operating system after gunicorn starts it, so two processes never produce the same sequence of draws.
- **One writer.** The API only reads posteriors. It writes events to the Redis stream, and the worker is the only process that changes α and β. Two clicks that arrive in the same millisecond are two stream entries, and the worker applies both in order, so no update is lost.
- **Clicks belong to impressions.** Each click names its `impression_id`, which is tied to one user and one experiment, so one visitor's click can never be credited to another visitor's ad.
- **Everyone sees the same stats.** The stats page reads the shared posterior, so both visitors watch each other's clicks show up within a couple of seconds.

## 5. Policies

All policies share one interface:

```python
class Policy(Protocol):
    def select(self, state: ArmState, k: int, exclude: set[int], rng: np.random.Generator) -> list[int]: ...
    def update(self, state: ArmState, rewards: list[tuple[int, int]], dt: float) -> None: ...
```

| Policy | Purpose |
|---|---|
| `thompson` | The method under test (stationary Beta-Bernoulli). |
| `thompson_discounted` | Non-stationary variant (section 9). |
| `uniform` | A plain A/B/n test: random pairs. The baseline everyone recognizes. |
| `epsilon_greedy` | ε = 0.1, top-2 by empirical CTR. |
| `ucb1` | Top-2 by UCB1 index. |

**Thompson sampling serves the live site.** The deployed system runs one policy, stationary Thompson sampling, so every visitor and bot feeds the same posterior and the stats page shows a single learning curve. The other policies exist for comparison and run only in the offline simulator.

The code keeps the option of splitting traffic: an experiment's config can list several policies, and users are then hashed into buckets with `hash(user_id, experiment_id) mod K`, each bucket keeping its own posterior. That's off by default.

**Offline simulator.** `sim/run.py` runs the same `adbandit` functions with an in-memory store, a simulated clock and in-process bots, without HTTP, Redis or Postgres. It runs 50+ seeds per policy in seconds and produces the regret curves with confidence bands for the write-up, plotted with matplotlib. The live system is the demo, and the offline simulator supplies the statistically careful plots. Running both and getting matching results also tests that the infrastructure doesn't change the algorithm's behavior.

## 6. Position bias

Bots click more on the left slot (section 8.3). The server doesn't model this. It randomizes positions instead:

- Each selected arm lands left or right with probability ½, independent of everything else, so in expectation every arm gets the same mix of positions.
- The bias then scales every arm's measured CTR by the same average factor. The ranking stays correct and the bandit picks the right arm.
- The stats page shows CTR by position, overall and per arm, and estimates the bias as `CTR_left / CTR_right`. It plots this next to the population value from the bot scenario.

A position-based click model, P(click) = θ_a · κ_pos, is a possible later step. It isn't needed for a correct ranking and is left out of the first build.

## 7. Guardrails

### 7.1 "Not interested"

Each ad has a small "not interested" button. A dismissal is not a negative reward. The impression still counts as r = 0 for the CTR posterior, and the dismissal feeds a separate guardrail:

- Each arm has a dismiss-rate posterior: d_a ~ Beta(1 + dismissals_a, 1 + impressions_a − dismissals_a).
- The worker **pauses** an arm when it has ≥ 300 impressions and P(d_a > τ) ≥ 0.95, with τ = 2%.
- It never pauses an arm if that would leave fewer than two active arms. If several arms qualify, the ones most clearly above τ are paused first.
- A paused arm gets no traffic in any bucket. The stats page shows when it was paused, its dismiss rate, and an estimate of the exposure saved (impressions it would have received under its pre-pause traffic share). Paused arms are re-enabled by hand in the Django admin.

Pausing stays separate from the reward on purpose. The CTR posterior keeps a clean interpretation, and the guardrail can stop an arm that sits in the middle on clicks but still annoys users.

### 7.2 Stopping rule

Every 10 s the worker estimates the following from 10,000 joint posterior draws:

- **P(best)_a**, the fraction of draws in which arm a has the highest θ.
- **Potential value remaining**, the 95th percentile of `(max_a θ_a − θ_leader) / θ_leader` across the draws, where the leader is the arm with the highest P(best).

The experiment is **conclusive** when the leader has at least a minimum number of impressions (2,000 for the full scenario), every active arm has at least 10 finished windows (the learning phase), and either:

- P(best)_leader ≥ 0.95, or
- potential value remaining < 1%. This second condition handles near-ties, where two arms are so close that picking either one costs almost nothing, so waiting for P(best) to reach 0.95 could take indefinitely.

The minimum protects against stopping on an early lucky streak. Peeking is less of a problem for a Bayesian rule like this than for repeated significance tests, but it isn't free. The offline simulator measures how often the rule picks the wrong arm across seeds, and that number goes in the write-up.

Reaching a conclusion freezes the result but doesn't stop serving. The bandit keeps running and keeps putting traffic on the leader. The stats page marks the moment it became conclusive.

### 7.3 Per-user suppression

An arm a user dismissed is avoided for that user from then on, in any later session of the same experiment. This is kept in `exp:{e}:user:{u}:dismissed`, a Redis set with a 30-day expiry, and also in Postgres. It's the main way the vanilla system remembers anything about a user across sessions.

Avoiding is soft. If a user has dismissed so many arms that fewer than two others remain, the best of the dismissed arms fill in, ranked by their Thompson draws as usual. The tests cover a visitor who dismisses all eight arms and still gets two ads.

The offline runs confirm that bots use the button: in an hour of simulated traffic they dismissed 53 ads per run on average under Thompson sampling and 118 under uniform. A bot only dismisses the arm it likes least, and for 99% of bots that's one of the two neon-flash arms.

### 7.4 Operational safeguards

| Failure | Behavior |
|---|---|
| Redis restarts and loses its data | The worker rebuilds the posteriors and pending set by replaying the experiment's events from Postgres (`manage.py rebuild_state`). A test checks that replay gives identical posteriors. |
| Redis unreachable from Django | Serve a uniformly random pair from a catalog cached in Django's memory and mark the impressions `policy = fallback`, so they're left out of every comparison. |
| Worker falling behind | Stale posteriors are harmless for Thompson sampling. The stats page shows the stream backlog and flags it when it passes 10 s. |
| Server down | The GitHub Pages site still loads. The game works, the ad slots show a "demo server offline" note, and the stats page shows a saved reference run (section 12.4). |
| Kill switch | A switch in the Django admin freezes every bucket at its current allocation. |
| Abuse | The bot-control endpoints need an admin token, and the public endpoints are rate-limited per IP in Caddy. |

**Deliberately left out:** per-user frequency caps. A cap would make the traffic each arm receives depend on user history and complicate the regret comparison. It can be added after the vanilla results are in.

## 8. Users, sessions and bots

### 8.1 Identity

- `uid` identifies a user across sessions. It's a UUID that the page keeps in `localStorage` and sends with every request.
- `sid` identifies a session, which ends after 30 minutes of inactivity.
- Bot traffic is labeled `is_bot = true` through an `X-Bot-Id` header.

The page and the API are on different domains (github.io and the server's), so the server allows the Pages origin through CORS. Using `localStorage` instead of cookies avoids third-party cookie restrictions between the two domains.

### 8.2 Human visitors

Human clicks count. On the live demo you should be able to click an ad and watch the posterior move, so human events update the posterior exactly like bot events. The stats page splits impressions and clicks into humans and bots, and the regret chart (which needs the bots' ground truth) uses bot traffic only.

A single person generates two impressions every 15 s, so their clicks only visibly move the posterior when bots are off or slow. That's why there are two kinds of experiment (section 12.4): a live one with no bots, where every click shows, and a bots one, where visitors get ads from a posterior the bots already built.

### 8.3 Bot model

The ground truth is in `scenarios/*.json`. Django's selection and update code never reads it. Only the bot runner and the stats page's oracle panel do.

**True CTRs** (population means, position-averaged) for the default scenario. Shoe-only CTRs are set per banner style, and a worn photo multiplies the odds of a click by 1.3 within every style, so the bots prefer worn photos throughout:

| Banner style | Worn on feet | Shoe only |
|---|---|---|
| Classic fade | 6.4% | 5.0% |
| Classic static | 5.4% | 4.2% |
| Neon fade | 3.6% | 2.8% |
| Neon flash | 1.6% | 1.2% |

The best pair is worn + classic fade with worn + classic static. The race for second place is close (5.4% vs. shoe only + classic fade at 5.0%), and the two neon-flash arms are clearly bad.

**Per-bot preferences.** Each bot gets its own CTR per arm: `logit(θ_bot,a) = logit(θ_a) + ε`, with ε ~ N(0, 0.3²). That makes bots differ a little while keeping the population ranking. Personalization (section 14) needs larger, structured differences, and its scenario adds them.

**Position bias.** Each bot has a bias b ~ N(0.12, 0.05²), clipped to [0, 0.4]. Its click probability is `θ_bot,a · (1 + b)` in the left slot and `θ_bot,a · (1 − b)` in the right slot. The two multipliers average to 1, so the position-averaged CTR is still θ_bot,a.

**Click delay.** The delay is lognormal with a median of 3 s and σ = 0.8. A click that would come after the ad rotates away (about 2% of them) never happens.

**"Not interested."** A bot considers an ad genuinely bad if it falls in that bot's own bottom 10% of arms by θ_bot (with 8 arms, the single worst one). When such an ad is shown and not clicked, the bot dismisses it with probability 0.25. Otherwise the bot never dismisses. Bot preferences differ, so for a few bots a different arm ends up in the bottom 10%. For most bots the worst arm is one of the two neon-flash arms, so the guardrail should pause those and nothing else. The stats page shows whether it does. A small misclick rate for other ads is a config option (default 0) for testing that the guardrail doesn't fire on noise.

**Sessions.**

- New bots arrive as a Poisson process. The rate is configurable and can follow a time-of-day curve.
- A session lasts Geometric(mean 8) rotations, so about two minutes.
- After a session ends, the bot returns for another session with probability 0.4, after an exponential gap. Its `uid` and its preferences stay the same.

### 8.4 The live bot runner

`bots_runner` is a separate process that visits the site through the public API, the same requests a browser makes. Each bot comes from `adbandit.bots`, the model the offline simulator uses, and reacts on the same schedule: it asks for a pair, clicks or dismisses after its own delay, and asks for the next pair 15 s later. Its requests carry a bot key header, so its visitors are stored as bots and the stats page can separate them from people.

```
 admin: POST /api/bots {minutes, rate}  ──►  Redis "bots:run" (experiment, scenario, rate, until)
                                                   │ checked every 2 s
 bots_runner ◄─────────────────────────────────────┘
   │ until the time is up, or the run is cancelled, or another experiment becomes active:
   │   new bot arrives (Poisson: slow 0.5/s, fast 2/s)
   │     └─ session of ~8 rotations: POST /api/slots → maybe GET the click link or POST /api/dismiss
   ▼
 the same API, worker and posterior as human visitors
```

Bots run in real time. Compressing time for them would also mean shortening the server's 15 s click windows, which human visitors share, so long horizons are left to the offline simulator. A five-minute live run is enough to watch the posterior settle on the demo scenario. Live experiments refuse bots, a run lasts at most 15 minutes, and the runner caps bots online at once (400 by default) to protect a small server.

**Check against the simulator.** The live system and the simulator should agree, since they share the bot model and the bandit code. Section 16 (phase 5) records the comparison.

## 9. Non-stationarity

**Drift scenarios.** A scenario can schedule changes, for example: halfway through the run, the shoe-only classic-static arm goes from 4.2% to 7.5%, which makes it the new best arm. This models a seasonal effect or an ad going stale.

**Discounted Thompson sampling.** Each tick shrinks the evidence toward the prior before adding new rewards:

```
α_a ← α0 + γ^Δt · (α_a − α0)
β_a ← β0 + γ^Δt · (β_a − β0)
```

γ is set from a half-life h in experiment time (default 30 minutes), γ = 2^(−1/h). The effective memory is about h / ln 2 of traffic, so old evidence fades and the posterior widens again, which lets the policy notice that the drifted arm has improved.

**What the drift results show.** Stationary Thompson sampling is slow to move traffic to the drifted arm because an hour of evidence says it's mediocre. The discounted version switches quickly: in the offline two-hour runs it gave the drifted arm 40% of the traffic about 12 minutes after the change, and lost 270 clicks after the change against stationary Thompson's 1,102. The cost is that it pays some extra regret when nothing changes (174 vs. 116). The README's drift figure plots each policy's traffic share with the change marked.

**Drift stays offline.** The live site runs only stationary Thompson sampling, and live bots run in real time for at most 15 minutes, so a drift halfway through an hour would never be reached. Drift is studied in the simulator, where an hour takes seconds and 50 seeds per policy are cheap.

The stopping rule (section 7.2) assumes stationarity. In a drift scenario it means "conclusive for the current regime". The simulator records only the first conclusive moment, and so does the live worker (`Experiment.concluded_at`, set once).

## 10. Data model

### 10.1 Postgres (Django models)

```
Experiment    id, name, kind (live / bots), scenario, policy, bot_rate, config (json),
              status (active / archived; at most one active), created_at, activated_at, archived_at, concluded_at
Arm           id (0–7, the same index adbandit uses), slug, photo_type, style, label
Creative      id, arm, path, photo, width, height
Visitor       id (uuid from the browser's localStorage), is_bot, first_seen
Impression    id (uuid), experiment, policy, visitor, session (uuid), arm, creative, position, sampled_theta,
              served_at, deadline_at, reward (null until the window closes), dismissed, attributed_at
Click         impression (pk), clicked_at, delay_ms, late
Dismissal     impression (pk), dismissed_at
ArmPause      experiment, arm, paused_at, impressions, dismissals (one per experiment and arm)
```

`Impression` is indexed on `(experiment, served_at)`. Every table is browsable in the Django admin. A visitor's dismissed arms aren't a separate table: they're the visitor's `Dismissal` rows within the experiment. `Snapshot` stores the served counts, P(best), value remaining and regret every 10 s while they change, for the stats page's history charts. Request latency isn't a table: the API keeps the last 1,000 `/api/slots` timings in a Redis list.

Rebuilding an experiment's Redis state from these tables is one query per count: α from clicks that weren't late, β from impressions with reward 0, dismissals, paused arms, and each visitor's dismissed arms. A test checks that the rebuilt state equals what the worker built live.

### 10.2 Redis keys

| Key | Type | Content |
|---|---|---|
| `active_experiment` | string | id of the experiment the API serves from |
| `exp:{e}:arms` | hash | per arm: `{arm}:s` counted clicks, `{arm}:f` no-clicks, `{arm}:d` dismissals. α = 0.5 + s, β = 9.5 + f |
| `exp:{e}:status` | hash | `{arm}` → paused (missing means active) |
| `events` | stream, trimmed to about 100,000 entries | impression, click, dismiss and close events |
| `worker:last_id` | string | the last stream entry the worker finished |
| `pending` | sorted set | impression_id scored by deadline |
| `imp:{id}` | hash, expires after 15 min | experiment, user, arm, policy, served_at, clicked flag, paused remaining time |
| `paused` | sorted set | impression_id scored by the time it was paused, for the 10-minute limit |
| `exp:{e}:user:{u}:dismissed` | set, expires after 30 d | arm ids |
| `stats:{e}` | string, expires after 2 s | cached stats response |

An archived experiment's keys expire after 30 days. Resuming one after that rebuilds them from Postgres.

The stats cache means that ten people watching the stats page cost the database the same as one.

## 11. Stats and figures

The statistics and the figures are computed in Python. `backend/ads/stats.py` gathers the numbers, and `adbandit.figures` turns them into Plotly figure dicts (data plus layout, in Plotly's JSON format). The stats endpoint returns those dicts, and the page passes each one straight to `Plotly.react()`. The tests load each dict into `plotly.graph_objects.Figure` to check that it's valid.

The README figures from the offline simulator are made with matplotlib.

## 12. Web pages and demo flow

### 12.1 Game page (`index.html`)

- **Sole Runner**, an original endless runner drawn with canvas shapes (`web/js/game.js`). A sneaker runs along a running track and jumps over cones, hurdles and puddles; holding the key jumps higher, and the track speeds up over time. It gives a human visitor a reason to stay on the page. Bots don't play it. The game pauses while the tab is hidden and waits for a key press when you come back, so clicking an ad never costs you a run.
- Two ad slots sit at the left and right of the game, each with a "not interested" button. On narrow screens the game goes on top and the ads sit side by side below it.
- Below the game, a small panel, "What the ad allocation agent believes right now", shows each arm's posterior mean with its 95% interval, its clicks and P(best), refreshed every 3 s. Your own click appears there within about a second, because the worker clears the stats cache whenever it changes the counts.
- The page talks to the API through `web/js/api.js`. It keeps a random visitor id in localStorage (no cookies, no personal data) and a session id in sessionStorage. `web/js/config.js` picks the API address: `localhost:8000` locally, the VM in production.
- Each slot has its own 15 s clock. Normally both clocks run out together, and the page asks the API for a pair, loads both ads and crossfades both slots in the same frame (600 ms). If the two clocks are within 300 ms of each other, they're treated as one and refilled together. This lives in `web/js/ad-slots.js`, and `web/rotation-demo.html` shows it with randomly picked ads, a time-left bar per slot and an event log.
- **Click.** The ad opens in a new tab. The clicked slot's clock stops at 0 and the ad stays on screen. When the visitor returns, only that slot gets a new ad with a fresh 15 s. The other slot keeps its ad and the rest of its 15 s, then rotates by itself. If the click didn't take the visitor away (for example a middle-click into a background tab), the clicked slot refills after 1 s.
- **Not interested.** The ad fades out at once and the slot refills with a new ad and a fresh 15 s. The other slot's clock isn't touched. In the browser test, the new ad appeared about 20 ms after the click.
- The page asks for a single ad when only one slot needs one, and tells the API which arm is in the other slot so the two slots don't show the same arm.
- The page preloads every creative in the background after the first pair appears, so a refill never waits on the network for an image.
- Each displayed ad gets its own `blob:` URL. Browsers may share one animation clock between `<img>` tags that load the same SVG file, which would make a repeated ad start mid-fade. A fresh copy makes every banner animation start at 0 s, in step with its 15 s on screen.
- While the tab is hidden both clocks stop and the page tells the API to pause their click windows (section 4.4), so nobody is credited with a no-click on an ad they couldn't see.

```
 slot clock runs out ──► ask API for 1 or 2 ads ──► crossfade in ──► clock starts (15 s)
        ▲                                                                   │
        │                ┌──────────────── click ◄─────────────────────────┤
        │                │  new tab opens, clock = 0, ad stays               │
        │                ▼                                                   │
        │      tab hidden: /api/pause, other clock stops                     │
        │      tab back:   /api/resume, other clock continues ──┐            │
        │                  clicked slot refills ────────────────┼──► (fresh 15 s)
        │                                                        │
        │                ┌──────────── not interested ◄──────────┼───────────┤
        │                │  fade out now, refill now,            │           │
        │                ▼  other clock untouched                │           │
        └────────────────────────────────────────────────────────┴───────────┘
```

### 12.2 Stats page (`stats.html`)

The page asks `/api/stats?figures=1` for everything every 3 s and draws what comes back. The numbers and the charts are computed in Python (`backend/ads/stats.py` and `adbandit/figures.py`); `web/js/stats.js` only places them on the page and sends admin actions.

```
 worker, every 10 s                    API, on request                      browser, every 3 s
 ──────────────────                    ───────────────                      ──────────────────
 counts changed? ──► Snapshot row      stats:{e}:full in Redis? ──yes──►    Plotly.react() for
 (served per arm,     in Postgres            │ no                           each figure dict,
  regret, P(best))                           ▼                              tiles and tables
        │                              read posterior from Redis,                 ▲
        └────────── history ─────────► snapshots and clicks from    ──JSON──────┘
                                       Postgres, build figure dicts,
                                       cache 2 s
```

The two-second cache means ten people watching cost the same as one. The worker deletes the cache whenever it changes the counts, so a click still shows up within about a second.

Top to bottom:

1. **Toolbar.** An experiment picker, a status badge (running, conclusive, archived) and a line with the experiment's kind, when it became conclusive and how long the bots have left.
2. **Tiles.** Ads served (and how many are still inside their 15 s window), clicks with the CTR over finished windows, "not interested" count, the leader with its P(best), value remaining, and impressions from people vs. bots.
3. **Leaderboard.** One row per arm, sorted by posterior mean: the 95% interval, served, clicks, observed CTR, P(best), dismiss rate and whether it's paused.
4. **Posteriors.** The Beta density of every arm in a 2 × 4 grid (photo type by banner style). A paused arm is drawn dotted.
5. **Share of impressions over time.** Stacked areas from the snapshots, so you can watch traffic pile onto the leader.
6. **Clicks lost.** Cumulative regret of Thompson sampling next to what a uniform A/B test would lose on the same traffic (section 12.3). Bots experiments only, since it needs the hidden truth.
7. **Worn vs. shoe only.** Estimated CTR of each photo type within each banner style, with P(worn is better).
8. **Left vs. right slot.** CTR per position with intervals, the measured ratio and, for bots, the ratio the bots' built-in bias implies.
9. **Seconds from showing an ad to its click.** A histogram with the 15 s cutoff marked and the late-click count.
10. **Guardrail.** Every pause: which ad, when, and its dismiss rate at the time.
11. **System health.** Open and paused click windows, events waiting for the worker, `/api/slots` p50 and p99 over the last 1,000 requests, and impressions in the last minute.

The admin panel (section 12.5) sits under the toolbar and opens from the Admin button.

**When the server is down** (the free VM restarting, or someone opening the GitHub Pages copy with no backend), the page loads `web/data/reference.json` instead and says so in a banner. That file is one seeded hour of the default scenario from the offline simulator, written by `python -m sim.reference` in the same shape as the API's answer, so the same drawing code shows it. In it, Thompson sampling is conclusive after 5.3 simulated minutes, on the right ad.

**Chart sizes.** Each chart is drawn at the exact width of its box, and redrawn when the box changes size. Plotly's own autosize would read the box's CSS height and flatten the charts, and drawing into a hidden box makes Plotly fall back to 700 px, so a box is shown before its first draw.

### 12.3 Regret definition

For a rotation that shows arms {a, b} when the best pair is {1*, 2*}:

```
regret = (θ_1* + θ_2*) − (θ_a + θ_b)
```

using the population ground-truth CTRs, averaged over positions, that apply at that moment in the scenario. This is pseudo-regret, based on expected rather than realized clicks, so it isn't noisy. Only bot traffic counts toward it, and the panel is labeled "oracle: uses simulation ground truth".

### 12.4 Experiments: start fresh, keep history, switch back

The live demo is meant to stay open: you play, click ads, and watch the posterior and the stats change. To start learning again from scratch without losing anything, the data is organized into **experiments**.

- **Two kinds of experiment.** A **live** experiment starts at the prior with no bots, so every impression and click comes from real visitors. It's the one to open while showing the project to someone: each click moves the posterior, and you can watch it happen on the stats page. A **bots** experiment lets bots build the posterior first. Real visitors then get ads drawn from what the bots taught it, and their clicks keep adding to it.
- **Every experiment is a separate run** with its own posterior, guardrail state, stopping-rule result and snapshots. Every impression, click and dismissal already carries an `experiment` id, so nothing is ever mixed.
- **Exactly one experiment is active.** Redis holds a pointer, `active_experiment`. The API serves ads from that experiment's posterior and tags new impressions with its id.
- **New experiment.** This creates an experiment with the prior as its posterior, makes it active, and marks the previous one `archived`. Starting a new experiment deletes nothing. The previous posterior, events and snapshots stay in Postgres, and its Redis keys stay until they expire.
- **Switch back.** The stats page lists every experiment. Choosing an archived one shows its stats as they were. **Make active** resumes it: its posterior is loaded from Redis, or rebuilt from its events in Postgres if Redis no longer has it, and new traffic adds to it from then on.
- **Impressions in flight.** An impression stays with the experiment it was served under. If you switch experiments while its window is open, its click or no-click still goes to the old one, so a switch never corrupts either posterior.
- **Delete.** An archived experiment can be deleted from the stats page, with a confirmation step. This removes its events, snapshots and Redis keys for good. The active experiment can't be deleted; switch away from it first. The intended routine is: create a live experiment, demo it, switch back to the bots experiment, delete the live one.
- **Settings per experiment:** the scenario that drives the bots, the bot rate (off, slow or fast), and the time speed. An archived experiment keeps its settings, so resuming it brings back the same bots.

```
            new experiment                   make active
  ┌──────────┐ ───────────► ┌──────────┐ ◄──────────── ┌──────────┐
  │ exp 1    │              │ exp 2    │               │ exp 1    │
  │ active   │              │ active   │ ────────────► │ active   │
  └──────────┘              └──────────┘   (exp 2 is   └──────────┘
   exp 1 archived:           exp 1 untouched archived,
   posterior, events,        in Postgres     resumable)
   snapshots kept
```

**Who can change it.** The site is public, so anyone can watch the active experiment, play and click ads. Creating, switching, deleting and starting bots need the admin key (section 12.5). Without it, a stranger could reset your demo while you're showing it to someone.

**Bots on demand.** Bots never run unattended. An experiment with bots on runs them for a set time (default five minutes) and then turns them off. The free server then sits idle the rest of the time, and only real visitors' clicks keep feeding the active experiment.

**Reference run.** The stats page also has a saved full-scenario result in the repo, `web/data/reference.json`. It loads instantly, even if the server is down (section 12.2).

### 12.5 The admin key

One secret controls the demo. Everything else on the site is public.

| Needs the key | Public |
|---|---|
| New experiment, make active, delete | Play the game, see and click ads, "not interested" |
| Start or stop bots | Stats, the experiment list, whether bots are running |

```
 stats page                        Caddy (HTTPS)          Django
 ──────────                        ─────────────          ──────
 "Admin" → type the key once
 POST /api/admin/check ──────────► ───────────────────►  compare with ADMIN_KEY
   X-Admin-Key: <key>                                     (constant-time compare)
            ◄─────────────── 200 ok / 403 ────────────────┘
 key kept in sessionStorage
 every admin action sends the same X-Admin-Key header ──► 403 unless it matches
```

- **Making the key.** `python -c "import secrets; print(secrets.token_urlsafe(32))"` prints 43 random characters (256 bits), far too many to guess. It goes in the server's `.env` file as `ADMIN_KEY=...`. That file is never committed, and in production the server refuses to start if the key is still the dev default.
- **Sending it.** Admin requests carry the key in an `X-Admin-Key` header, only over HTTPS. A header can't be attached by another website the way a cookie is sent automatically, so a malicious page can't trigger admin actions through your browser. CORS only lets the GitHub Pages origin send that header at all.
- **Checking it.** Django compares it with `hmac.compare_digest`, which takes the same time whether the first character or the last one is wrong, so timing reveals nothing.
- **Keeping it in the browser.** The stats page keeps the key in `sessionStorage`: it lasts until you close the tab and isn't shared with other tabs. All of a user's GitHub Pages sites share one origin (`<user>.github.io`), so the key isn't kept in `localStorage`, which every one of those sites could read. A "Forget key" button clears it.
- **Changing it.** Put a new value in `.env` and restart the API container. The old key stops working at once.
- **Not the Django admin.** `/admin/` is Django's own table browser, with a separate superuser username and password. The admin key doesn't open it.

## 13. Deployment

### 13.1 Local development

`docker compose up -d` starts only Postgres and Redis. Django, the worker and the bot runner run from the venv, so code changes take effect without rebuilding an image, and `adbandit` and the simulator need no Docker at all.

### 13.2 Server

Requirements: free for at least a year, always reachable when you want to show the project, and about 1 GB of RAM. Rough memory use:

| Service | Approx. RAM |
|---|---|
| Postgres (tuned small) | 100–150 MB |
| Redis | 20–50 MB |
| Django (2 gunicorn workers) | 150–200 MB |
| Worker | 80–100 MB |
| Bot runner (only during a demo) | 60–80 MB |
| Caddy | 20–30 MB |
| **Total** | **about 450–600 MB** |

Hosting options, at the time of writing (check current terms when signing up):

| Option | Cost | Lasts | Notes |
|---|---|---|---|
| Oracle Cloud Always Free (Ampere A1 VM) | Free | No end date | Far more than enough capacity. Needs a card for identity verification. Free machines are sometimes unavailable in a region, so creating one can take a few tries. |
| Azure for Students | Free credit | Renewable each year while a student | No card needed. The small free-tier VM has about 1 GB of RAM, enough with the tuning above plus a swap file. |
| DigitalOcean, through the GitHub Student Developer Pack | Free credit | About one year | Easy to use, but the credit runs out, and then the droplet starts costing money. |

The plan was Oracle Cloud first, with Azure for Students as the fallback. Oracle's sign-up failed, so the API runs on Azure for Students: a Standard_B2ats_v2 VM (2 vCPU, 1 GB of RAM) in North Central US with a 2 GB swap file. No card is on file, so nothing can be charged beyond the credit.

#### What runs on the server

`compose.prod.yml` runs everything from one image (`Dockerfile`): the API under gunicorn (2 processes × 4 threads), the worker, and the bot runner, plus Postgres, Redis and Caddy. Only Caddy publishes ports (80 and 443). The bots call the API by its internal name, so their traffic never leaves the VM. On every start the API runs its migrations, loads the catalog and collects the Django admin's static files into a volume that Caddy serves. Redis is set never to evict keys, because the posterior counts live there. The step-by-step guide, including how to stay within the student credit, is [DEPLOY.md](DEPLOY.md).

```
 internet ──443──► caddy ──► api:8000 (gunicorn) ──► redis, postgres
                     │                ▲
                     └─ /static/ ◄─── volume (collectstatic)
                                      │
                    bots ─────────────┘  (internal, only during a run)
                    worker ──► redis, postgres
```

This was run locally with `API_HOST=localhost`, and a browser test drove the Pages-layout copy of the site through Caddy over HTTPS (section 16, phase 8).

### 13.3 HTTPS and the domain

The API needs a domain name so Caddy can get a certificate. A free DuckDNS subdomain works. A free domain from the Student Developer Pack also works and looks nicer on a resume. The Pages site reads the API address from `web/js/config.js`. The Pages workflow writes it in from the repository variable `API_URL`.

### 13.4 Continuous integration

`.github/workflows/ci.yml` runs the whole test suite, with Postgres and Redis as service containers, on every push. `.github/workflows/pages.yml` publishes the site: `web/` at the root with the creatives and catalog beside it, which is where `CREATIVE_BASE = "./"` looks for them off localhost.

## 14. Personalization layer (designed now, built after vanilla)

### 14.1 Segments

Each user belongs to one segment, for example an age band combined with an interest persona (5–8 segments). Bots get their segment from the scenario. Humans pick one from a dropdown on their first visit.

The personalization scenario gives segments their own ground truth. For example, arm 6 is the best for one segment but sits mid-table overall. That gives personalization something real to find. A control scenario where segments don't differ checks that personalization doesn't hurt.

### 14.2 Level 1: per-segment Thompson sampling

Keep a separate Beta posterior for each (segment, arm), in keys `exp:{e}:pol:{p}:seg:{s}:arms`. Selection and attribution stay the same. This multiplies the data needed by the number of segments, which the offline simulator will quantify.

### 14.3 Level 2: hierarchical per-user prior

A user's prior for arm a starts from their segment's posterior mean μ_s,a, capped at m pseudo-impressions:

```
α_u,a = m · μ_s,a + S_u,a
β_u,a = m · (1 − μ_s,a) + F_u,a
```

S_u,a and F_u,a are this user's own clicks and non-clicks on arm a, so a few clicks from the user can move their posterior. m defaults to 20 and can be fitted per segment by empirical Bayes (method of moments over users' empirical CTRs) once enough users exist. The segment posterior keeps learning from all of its users.

This covers cold start at three levels:

- A new user starts from their segment's posterior.
- A new segment starts from the global posterior.
- A new arm starts from the global prior.

**Persistence.** `user:{u}:arms` is a Redis hash of S_u,a and F_u,a with a 90-day expiry, mirrored to a Postgres `UserArmCounts` table. A returning user's counts load on their next request, so their preferences carry across sessions.

### 14.4 Evaluation

Compare global Thompson sampling, per-segment Thompson sampling and the hierarchical version on both scenarios. Regret is measured against a **per-segment oracle** (the best pair for each segment), since the global oracle would understate what personalization can gain. The expected result is that the hierarchical version wins on the personalization scenario and roughly ties global Thompson sampling on the control.

## 15. README assets

- The system diagram from section 2.1, rendered to a colored SVG with mermaid-cli. The Mermaid source stays in `docs/`.
- Regret, traffic-share and drift plots from the offline simulator (matplotlib, PNG).
- Screenshots and short GIFs of the game page and stats page, captured with Playwright.

## 16. Build plan

| Phase | Deliverable | Done when |
|---|---|---|
| 0 ✓ | Dev environment | Docker Desktop works, `docker compose up` starts Postgres and Redis, and the Python venv is set up. |
| 1 ✓ | `adbandit` and the offline simulator | Thompson sampling beats uniform on regret across 50 seeds, the stopping rule's wrong-pick rate is measured, and unit tests pass for the Beta update, top-2 selection, attribution window and discounting. |
| 2 ✓ | Ad generator and catalog | 40 animated SVG creatives for 8 arms, loaded into Postgres. |
| 3 ✓ | Django API, Redis and the worker | A scripted client's clicks show up in the posterior at once, late clicks are excluded, paused windows resume with their remaining time, two concurrent clients get independent draws, and replaying Postgres rebuilds identical posteriors. |
| 4 ✓ | Game page with two slots and dismiss buttons | Playable against the local stack, with impressions, clicks, dismissals and pauses logged. A browser test drives the real page against the local API and worker: the click is counted within 1.5 s, only the clicked slot changes on return, "not interested" swaps the ad for another arm, and closing the page closes its windows. |
| 5 ✓ | HTTP bot runner and the demo scenario | Done. A five-minute live run on the demo scenario (3,310 pageviews, 430 clicks, no errors, one click logged as late) lost 44.5 clicks to regret, inside the offline simulator's 90% band of 18 to 51 for the same five minutes (40 seeds, median 32). It gave the best ad 42.9% of traffic against 45.3% offline, and it reached a conclusive result naming the right winner. |
| 6 ✓ | Stats page and experiments | Done. A browser test unlocks the admin panel (a wrong key is refused), creates a bots experiment, runs bots for a minute and sees the history charts appear, stops them, makes the old experiment active again, deletes the test one, and then blocks the API to check that the saved run loads with all six charts. Every chart fits its box. Switching mid-window is covered by the API tests (in-flight ads stay with their experiment). |
| 7 ✓ | Guardrail, stopping rule and drift scenario | Done. Offline: the guardrail paused a neon-flash arm in 17 of 50 Thompson runs, the stopping rule picked the right ad in 247 of 250 conclusive runs (5.8 minutes on average for Thompson), and discounted Thompson recovered after the drift (above). Live: a test checks that a guardrail pause and the conclusive moment reach the stats page, and the game page names the winner once it's conclusive. |
| 8 (prepared) | Deployment and README assets | The API runs on the free VM behind HTTPS, the site is live on github.io, and the README has the diagram, plots, screenshots and GIFs. |
| **Checkpoint** | Test and review the vanilla results | |
| 9 | Personalization levels 1 and 2 | The section 14.4 comparison, run on both scenarios. |
