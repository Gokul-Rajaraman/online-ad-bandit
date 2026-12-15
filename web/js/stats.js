// The stats page. Every number and chart comes from the API, computed in Python; this file only
// puts them on the page and sends admin actions.

import { API_BASE } from "./config.js";

const KEY_STORAGE = "adbandit.adminKey"; // sessionStorage: this tab only (see docs/DESIGN.md 12.5)
const REFRESH_MS = 3000;
const PLOTLY_CONFIG = { displayModeBar: false };
const FIGURES = ["posteriors", "traffic", "regret", "worn_vs_shoe", "position", "click_delay"];

const $ = (id) => document.getElementById(id);
// Charts get an explicit width from their box and keep the height their figure asks for. Plotly's own
// autosize would take the box's CSS height instead and squash them.
const contentWidth = (el) => {
  const style = getComputedStyle(el);
  return Math.floor(el.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight));
};
const drawFigure = (el, fig) => {
  const width = contentWidth(el);
  el.dataset.width = width;
  el.figure = fig;
  return Plotly.react(el, fig.data, { ...fig.layout, width }, PLOTLY_CONFIG);
};
const resizer = new ResizeObserver((entries) => {
  requestAnimationFrame(() => {
    for (const { target } of entries) {
      if (target.figure && Number(target.dataset.width) !== contentWidth(target)) drawFigure(target, target.figure);
    }
  });
});
const pct = (x, digits = 1) => (x === null || x === undefined ? "–" : `${(100 * x).toFixed(digits)}%`);
const num = (n) => (n === null || n === undefined ? "–" : Number(n).toLocaleString());
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const time = (iso) => (iso ? new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "");

const state = {
  experiment: Number(new URLSearchParams(location.search).get("experiment")) || null,
  experiments: [],
  reference: false,
  key: sessionStorage.getItem(KEY_STORAGE),
  last: null,
};

// --- API ------------------------------------------------------------------------------------

async function api(path, { method = "GET", body, admin = false } = {}) {
  const headers = {};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (admin) headers["X-Admin-Key"] = state.key ?? "";
  const response = await fetch(API_BASE + path, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw Object.assign(new Error(data.error || `${response.status}`), { status: response.status });
  return data;
}

// --- loading ---------------------------------------------------------------------------------

async function loadExperiments() {
  const { experiments } = await api("/api/experiments");
  state.experiments = experiments;
  if (!state.experiment || !experiments.some((e) => e.id === state.experiment)) {
    state.experiment = experiments.find((e) => e.status === "active")?.id ?? experiments[0]?.id ?? null;
  }
  $("experiment-select").innerHTML = experiments
    .map((e) => `<option value="${e.id}" ${e.id === state.experiment ? "selected" : ""}>
        #${e.id} ${esc(e.name)} · ${e.kind} · ${e.status}</option>`)
    .join("");
  renderExperimentTable();
}

async function refresh() {
  if (document.hidden) return;
  try {
    if (!state.experiments.length) await loadExperiments();
    if (state.experiment === null) {
      renderEmpty();
      return;
    }
    const data = await api(`/api/stats?figures=1&experiment=${state.experiment}`);
    if (state.reference) {
      state.reference = false;
      $("reference-notice").classList.remove("on");
    }
    render(data);
  } catch (error) {
    if (error.status) {
      console.warn(error);
      return;
    }
    await showReference(); // network error: the server is asleep or down
  }
}

async function showReference() {
  if (state.reference) return;
  try {
    const data = await (await fetch("data/reference.json")).json();
    state.reference = true;
    $("reference-notice").classList.add("on");
    $("experiment-select").innerHTML = `<option>${esc(data.experiment_info.name)}</option>`;
    render(data);
  } catch (error) {
    console.warn("no reference run either", error);
  }
}

// --- rendering -------------------------------------------------------------------------------

function render(data) {
  state.last = data;
  const info = data.experiment_info;
  const badge = $("status-badge");
  let status = info.status === "active" ? "running" : info.status;
  if (data.conclusive || info.concluded_at) status = info.status === "active" ? "conclusive" : status;
  badge.className = `badge ${status}`;
  badge.textContent = { running: "Running", conclusive: "Conclusive", archived: "Archived", reference: "Saved run" }[status] ?? status;

  const parts = [info.kind === "live" ? "Live: real visitors only" : `Bots, ${esc(info.scenario)} scenario`];
  if (info.concluded_at) parts.push(`conclusive since ${time(info.concluded_at)}`);
  if (info.conclusive_after_minutes != null) {
    parts.push(`conclusive after ${info.conclusive_after_minutes} of ${info.duration_minutes} simulated minutes`);
  }
  if (data.bots?.running && data.bots.experiment === info.id) {
    parts.push(`bots running, ${Math.ceil(data.bots.seconds_left / 60)} min left`);
  }
  $("status-detail").innerHTML = parts.join(" · ");

  renderTiles(data);
  renderLeaderboard(data);
  renderFigures(data.figures);
  renderPauses(data);
  renderHealth(data.health);
  renderBotsStatus(data);
}

function renderEmpty() {
  $("tiles").innerHTML = `<div class="tile"><div class="label">No experiments yet</div>
    <div class="note">Unlock the admin panel to create one.</div></div>`;
}

function tile(label, value, note = "") {
  return `<div class="tile"><div class="label">${label}</div><div class="value">${value}</div>
    <div class="note">${note}</div></div>`;
}

function renderTiles(data) {
  const leader = data.arms[data.leader];
  const served = data.arms.reduce((sum, a) => sum + a.served, 0);
  const ctr = data.impressions ? data.clicks / data.impressions : null; // over closed windows only
  const remaining = data.value_remaining_95 > 1 ? "over 100%" : pct(data.value_remaining_95);
  const v = data.visitors;
  $("tiles").innerHTML = [
    tile("Ads served", num(served), `${num(data.pending)} still inside their 15 s click window`),
    tile("Clicks", num(data.clicks), `CTR ${pct(ctr, 2)} over ${num(data.impressions)} finished windows`),
    tile('"Not interested"', num(data.dismissals), "feeds the guardrail, not the reward"),
    tile("Leader", esc(leader.short_label), `P(best) ${leader.p_best.toFixed(2)}`),
    tile(
      "Value remaining",
      remaining,
      "95% sure no other ad beats the leader by more than this",
    ),
    tile("Visitors", `${num(v.humans.impressions)} / ${num(v.bots.impressions)}`, "impressions: people / bots"),
  ].join("");
}

function renderLeaderboard(data) {
  const rows = [...data.arms].sort((a, b) => b.posterior_mean - a.posterior_mean);
  $("leaderboard").innerHTML =
    `<thead><tr><th>Ad</th><th>Status</th><th class="num">Estimated CTR</th><th class="num">95% interval</th>
      <th class="num">Served</th><th class="num">Clicks</th><th class="num">Observed CTR</th>
      <th class="num">P(best)</th><th class="num">"Not interested"</th></tr></thead><tbody>` +
    rows
      .map((a) => {
        const cls = [a.arm === data.leader ? "leader" : "", a.status === "paused" ? "paused" : ""].join(" ");
        return `<tr class="${cls}"><td title="${esc(a.label)}">${esc(a.short_label)}</td><td>${a.learning ? `learning, ${num(a.served)} of ${data.learning_showings}` : a.status}</td>
          <td class="num">${pct(a.posterior_mean, 2)}</td>
          <td class="num">${pct(a.ci95[0], 1)} to ${pct(a.ci95[1], 1)}</td>
          <td class="num">${num(a.served)}</td><td class="num">${num(a.clicks)}</td>
          <td class="num">${pct(a.ctr, 2)}</td><td class="num">${a.p_best.toFixed(2)}</td>
          <td class="num">${pct(a.dismiss_rate, 1)}</td></tr>`;
      })
      .join("") +
    "</tbody>";
}

function renderFigures(figures) {
  if (!window.Plotly) return; // the CDN script is deferred; the next refresh draws them
  for (const name of FIGURES) {
    const el = $(`fig-${name}`);
    const fig = figures?.[name];
    if (!fig) {
      if (el.dataset.drawn) {
        resizer.unobserve(el);
        Plotly.purge(el);
        delete el.figure;
      }
      el.innerHTML = "";
      delete el.dataset.drawn;
      el.classList.add("off");
      continue;
    }
    el.classList.remove("off"); // show the box first, so Plotly measures its real width
    drawFigure(el, fig);
    if (!el.dataset.drawn) resizer.observe(el);
    el.dataset.drawn = "1";
  }
}

function renderPauses(data) {
  if (!data.pauses?.length) {
    $("pauses").innerHTML = "<p>No ad has been paused in this experiment.</p>";
    return;
  }
  $("pauses").innerHTML = data.pauses
    .map((p) => {
      const arm = data.arms[p.arm];
      const when = p.paused_at_minutes !== undefined ? `after ${p.paused_at_minutes.toFixed(1)} min` : time(p.paused_at);
      return `<p><strong>${esc(arm.short_label)}</strong> paused ${when}, with ${num(p.dismissals)} "not interested"
        out of ${num(p.impressions)} impressions (${pct(p.dismissals / Math.max(1, p.impressions), 1)}).</p>`;
    })
    .join("");
}

function renderHealth(h) {
  if (!h) {
    $("health").innerHTML = '<div class="tile"><div class="note">Not available for a saved run.</div></div>';
    return;
  }
  const ms = (v) => (v === null ? "–" : `${v.toFixed(1)} ms`);
  $("health").innerHTML = [
    tile("Open click windows", num(h.pending_windows)),
    tile("Paused windows", num(h.paused_windows), "tabs in the background"),
    tile("Events waiting for the worker", num(h.event_backlog)),
    tile("/api/slots p50 · p99", `${ms(h.slots_ms_p50)} · ${ms(h.slots_ms_p99)}`, "last 1,000 requests"),
    tile("Impressions in the last minute", num(h.impressions_last_minute)),
  ].join("");
}

// --- admin -----------------------------------------------------------------------------------

function showAdmin(unlocked) {
  $("admin-unlock").hidden = unlocked;
  $("admin-controls").hidden = !unlocked;
}

async function unlock(key) {
  state.key = key;
  try {
    await api("/api/admin/check", { method: "POST", admin: true });
    sessionStorage.setItem(KEY_STORAGE, key);
    $("admin-error").textContent = "";
    showAdmin(true);
    return true;
  } catch (error) {
    state.key = null;
    sessionStorage.removeItem(KEY_STORAGE);
    $("admin-error").textContent = error.status === 403 ? "That key isn't right." : "Couldn't reach the server.";
    showAdmin(false);
    return false;
  }
}

async function adminAction(fn) {
  $("admin-action-error").textContent = "";
  try {
    await fn();
    await loadExperiments();
    await refresh();
  } catch (error) {
    $("admin-action-error").textContent = error.message;
    if (error.status === 403) showAdmin(false);
  }
}

function renderExperimentTable() {
  $("experiment-table").innerHTML =
    `<thead><tr><th>#</th><th>Name</th><th>Kind</th><th>Status</th><th>Created</th><th></th></tr></thead><tbody>` +
    state.experiments
      .map(
        (e) => `<tr><td>${e.id}</td><td>${esc(e.name)}</td><td>${e.kind}</td><td>${e.status}</td>
          <td>${time(e.created_at)}</td><td><div class="actions">
            <button class="button ghost" data-view="${e.id}">View</button>
            ${e.status === "archived" ? `<button class="button ghost" data-activate="${e.id}">Make active</button>
              <button class="button danger" data-delete="${e.id}">Delete</button>` : ""}
          </div></td></tr>`,
      )
      .join("") +
    "</tbody>";
}

function renderBotsStatus(data) {
  const info = data.experiment_info;
  const active = state.experiments.find((e) => e.status === "active");
  const canRun = active && active.kind === "bots";
  $("bots-start").disabled = !canRun;
  if (data.bots?.running) {
    $("bots-status").textContent = `Bots are running on experiment #${data.bots.experiment} (${data.bots.rate}), ` +
      `${Math.ceil(data.bots.seconds_left / 60)} min left.`;
  } else if (!active) {
    $("bots-status").textContent = "No active experiment.";
  } else if (!canRun) {
    $("bots-status").textContent = `The active experiment (#${active.id}) is live, so bots are off: its data comes from real visitors only.`;
  } else {
    $("bots-status").textContent = `Bots will visit the active experiment, #${active.id} (${info.id === active.id ? "shown here" : esc(active.name)}).`;
  }
}

function bindAdmin() {
  $("admin-button").addEventListener("click", () => {
    const panel = $("admin-panel");
    panel.hidden = !panel.hidden;
    if (!panel.hidden && !state.key) $("admin-key").focus();
  });
  $("admin-form").addEventListener("submit", (e) => {
    e.preventDefault();
    unlock($("admin-key").value.trim());
    $("admin-key").value = "";
  });
  $("forget-key").addEventListener("click", () => {
    sessionStorage.removeItem(KEY_STORAGE);
    state.key = null;
    showAdmin(false);
  });
  for (const radio of document.querySelectorAll('input[name="kind"]')) {
    radio.addEventListener("change", () => {
      $("scenario-row").hidden = document.querySelector('input[name="kind"]:checked').value !== "bots";
    });
  }
  $("new-experiment").addEventListener("submit", (e) => {
    e.preventDefault();
    const kind = document.querySelector('input[name="kind"]:checked').value;
    adminAction(async () => {
      const created = await api("/api/experiments", {
        method: "POST",
        admin: true,
        body: { name: $("new-name").value.trim(), kind, scenario: kind === "bots" ? $("new-scenario").value : "default" },
      });
      state.experiment = created.id;
      $("new-name").value = "";
    });
  });
  $("bots-form").addEventListener("submit", (e) => {
    e.preventDefault();
    adminAction(() =>
      api("/api/bots", { method: "POST", admin: true, body: { minutes: Number($("bot-minutes").value), rate: $("bot-rate").value } }),
    );
  });
  $("bots-stop").addEventListener("click", () => adminAction(() => api("/api/bots", { method: "DELETE", admin: true })));
  $("experiment-table").addEventListener("click", (e) => {
    const button = e.target.closest("button");
    if (!button) return;
    if (button.dataset.view) {
      selectExperiment(Number(button.dataset.view));
    } else if (button.dataset.activate) {
      const id = Number(button.dataset.activate);
      adminAction(async () => {
        await api(`/api/experiments/${id}/activate`, { method: "POST", admin: true });
        state.experiment = id;
      });
    } else if (button.dataset.delete) {
      const id = Number(button.dataset.delete);
      const exp = state.experiments.find((x) => x.id === id);
      if (!confirm(`Delete experiment #${id} "${exp?.name}" and all its data? This can't be undone.`)) return;
      adminAction(async () => {
        await api(`/api/experiments/${id}`, { method: "DELETE", admin: true });
        if (state.experiment === id) state.experiment = null;
      });
    }
  });
}

function selectExperiment(id) {
  state.experiment = id;
  const url = new URL(location.href);
  url.searchParams.set("experiment", id);
  history.replaceState(null, "", url);
  $("experiment-select").value = String(id);
  refresh();
}

// --- start -----------------------------------------------------------------------------------

$("experiment-select").addEventListener("change", (e) => selectExperiment(Number(e.target.value)));
bindAdmin();
if (state.key) unlock(state.key);
else showAdmin(false);
window.addEventListener("load", refresh); // after the deferred Plotly script
refresh();
setInterval(refresh, REFRESH_MS);
setInterval(() => !state.reference && loadExperiments().catch(() => {}), 15000);
document.addEventListener("visibilitychange", refresh);
