// Two ad slots, left and right, each with its own 15-second clock.
//
// Normally both slots get new ads together every 15 seconds. Each slot can also end early:
//   - clicked: that ad's job is done. It's replaced when the visitor comes back to this tab
//     (the click opens a new tab), or after a second if the new tab opened in the background.
//   - dismissed ("Not interested"): replaced straight away.
// The other slot keeps the time it had left. While the tab is hidden both clocks pause, and the
// page tells the server so the click windows of the ads on screen pause too.
//
// The choice of ads isn't made here. `nextAds` asks the server, which runs Thompson sampling.
//
// Each displayed ad gets its own blob: URL. Browsers can share one animation timeline between
// <img> tags that load the same SVG file, so a repeated ad could start mid-fade. A fresh blob URL
// is a fresh SVG document, and its banner animation always starts at 0 s.

const SIDES = ["left", "right"];
const IN_STEP_MS = 300; // slots ending this close together rotate together
const svgText = new Map(); // creative path -> SVG source, fetched once

async function loadSvg(path) {
  if (!svgText.has(path)) {
    const response = await fetch(path);
    if (!response.ok) throw new Error(`could not load ${path}: ${response.status}`);
    svgText.set(path, await response.text());
  }
  return URL.createObjectURL(new Blob([svgText.get(path)], { type: "image/svg+xml" }));
}

/**
 * An Ad is {creative: "path/to.svg", href, label, impressionId, arm}.
 *
 * Options:
 *   slots      {left: HTMLElement, right: HTMLElement}
 *   nextAds    ({sides, showing, previous}) => Promise<{[side]: Ad}>
 *              `sides` are the slots to fill; `showing` maps any other slot to the ad it keeps,
 *              so the server can avoid showing the same arm twice; `previous` maps each slot being
 *              filled to the ad it is replacing, so the new ad uses a different photo.
 *   rotationMs time each ad stays on screen (default 15000)
 *   fadeMs     crossfade duration (default 600)
 *   onShow(sides, ads), onClick(side, ad), onDismiss(side, ad)
 *   onPause(ads)   tab hidden: these ads' windows should pause
 *   onResume(ads)  tab visible again: these ads' windows continue
 *   onLeave(ads)   page closing: these ads' windows can close now
 *   preload    creative paths to download in the background after the first ads appear, so a
 *              replacement (after a click or "Not interested") shows without a wait
 */
export class AdSlots {
  constructor(options) {
    Object.assign(this, { rotationMs: 15000, fadeMs: 600 }, options);
    this.state = { left: null, right: null }; // per side: {ad, element, remaining, startedAt, timer, clicked}
    document.addEventListener("visibilitychange", () => (document.hidden ? this.#pause() : this.#resume()));
    window.addEventListener("pagehide", () => this.onLeave?.(this.#openAds()));
  }

  start() {
    this.#refill(SIDES).then(() => this.#preload());
  }

  async #preload() {
    for (const path of this.preload ?? []) {
      try {
        await loadSvg(path).then(URL.revokeObjectURL);
      } catch {
        // not fatal: the ad will be fetched when it's needed
      }
    }
  }

  /** Milliseconds left for each side's current ad (for progress bars and tests). */
  timeLeft() {
    return Object.fromEntries(SIDES.map((side) => [side, this.#remaining(this.state[side])]));
  }

  // --- rotation -----------------------------------------------------------------------------

  async #refill(sides) {
    for (const side of sides) this.#disarm(this.state[side]);
    const showing = {};
    const previous = {};
    for (const side of SIDES) {
      if (!this.state[side]) continue;
      if (sides.includes(side)) previous[side] = this.state[side].ad;
      else showing[side] = this.state[side].ad;
    }
    let ads, elements;
    try {
      ads = await this.nextAds({ sides, showing, previous });
      elements = await Promise.all(sides.map((side) => this.#prepare(side, ads[side])));
    } catch (error) {
      console.error("could not load the next ads:", error);
      setTimeout(() => this.#refill(sides), 3000);
      return;
    }
    // Every new ad is decoded and ready, so they all appear in the same frame.
    requestAnimationFrame(() => {
      sides.forEach((side, i) => {
        this.#swap(side, elements[i]);
        this.state[side] = { ad: ads[side], element: elements[i], remaining: this.rotationMs, clicked: false };
        if (!document.hidden) this.#arm(side);
      });
      this.onShow?.(sides, ads);
    });
  }

  #arm(side) {
    const slot = this.state[side];
    slot.startedAt = performance.now();
    slot.timer = setTimeout(() => this.#expire(side), slot.remaining);
  }

  #disarm(slot) {
    if (!slot) return;
    clearTimeout(slot.timer);
    slot.timer = null;
  }

  #remaining(slot) {
    if (!slot) return 0;
    if (slot.timer === null || slot.timer === undefined) return slot.remaining;
    return Math.max(0, slot.remaining - (performance.now() - slot.startedAt));
  }

  #expire(side) {
    const other = this.state[side === "left" ? "right" : "left"];
    const together = other && other.timer && this.#remaining(other) < IN_STEP_MS;
    this.#refill(together ? SIDES : [side]);
  }

  // --- visibility ---------------------------------------------------------------------------

  #pause() {
    for (const side of SIDES) {
      const slot = this.state[side];
      if (!slot || slot.timer === null) continue;
      slot.remaining = this.#remaining(slot);
      this.#disarm(slot);
    }
    this.onPause?.(this.#openAds());
  }

  #resume() {
    const clicked = SIDES.filter((side) => this.state[side]?.clicked);
    const waiting = SIDES.filter((side) => {
      const slot = this.state[side];
      return slot && !slot.ending && slot.timer === null;
    });
    this.onResume?.(waiting.map((side) => this.state[side].ad));
    for (const side of waiting) this.#arm(side);
    if (clicked.length) this.#refill(clicked);
  }

  /** Ads on screen whose click window is still open (not clicked yet). */
  #openAds() {
    return SIDES.map((side) => this.state[side]).filter((slot) => slot && !slot.clicked).map((slot) => slot.ad);
  }

  // --- elements -----------------------------------------------------------------------------

  async #prepare(side, ad) {
    const url = await loadSvg(ad.creative);
    const wrapper = document.createElement("div");
    wrapper.className = "ad";
    wrapper.dataset.side = side;
    wrapper.dataset.label = ad.label ?? "";
    wrapper.innerHTML = `
      <a class="ad-link" href="${ad.href ?? "#"}" target="_blank" rel="noopener">
        <img alt="${ad.label ?? "Ad"}" src="${url}">
      </a>
      <button class="ad-dismiss" type="button" title="Not interested">Not interested</button>`;
    await wrapper.querySelector("img").decode();
    wrapper.querySelector(".ad-link").addEventListener("click", () => this.#clicked(side, wrapper));
    wrapper.querySelector(".ad-dismiss").addEventListener("click", () => this.#dismissed(side, wrapper));
    wrapper.blobUrl = url;
    return wrapper;
  }

  #clicked(side, wrapper) {
    const slot = this.state[side];
    if (!slot || slot.element !== wrapper || slot.ending) return;
    slot.clicked = slot.ending = true;
    this.#disarm(slot);
    slot.remaining = 0;
    this.onClick?.(side, slot.ad);
    // Usually the new tab takes focus and this tab is hidden; the slot is refilled on return.
    // If the new tab opened in the background, refill after a moment instead.
    setTimeout(() => {
      if (!document.hidden && this.state[side] === slot) this.#refill([side]);
    }, 1000);
  }

  #dismissed(side, wrapper) {
    const slot = this.state[side];
    if (!slot || slot.element !== wrapper || slot.ending) return;
    slot.ending = true;
    this.#disarm(slot);
    slot.remaining = 0;
    this.onDismiss?.(side, slot.ad);
    this.#fadeOut(wrapper); // the disliked ad goes at once; the replacement fades in when it's loaded
    this.#refill([side]);
  }

  #swap(side, incoming) {
    const container = this.slots[side];
    for (const old of container.querySelectorAll(".ad:not(.leaving)")) this.#fadeOut(old);
    container.append(incoming);
    incoming.getBoundingClientRect(); // commit opacity 0 so the transition runs
    incoming.classList.add("on");
  }

  #fadeOut(element) {
    element.classList.remove("on");
    element.classList.add("leaving");
    setTimeout(() => {
      element.remove();
      URL.revokeObjectURL(element.blobUrl);
    }, this.fadeMs + 50);
  }
}
