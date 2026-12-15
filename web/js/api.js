// Talks to the Django API. Ads are chosen on the server; this only asks for them and reports what
// the visitor did.
//
// The visitor is a random id kept in localStorage, so a returning visitor keeps their "not
// interested" choices. There are no cookies and no personal data.

import { API_BASE, CREATIVE_BASE } from "./config.js";

// crypto.randomUUID exists only on https and localhost; getRandomValues works on any page.
function uuid() {
  if (crypto.randomUUID) return crypto.randomUUID();
  const b = crypto.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 0x0f) | 0x40; // version 4
  b[8] = (b[8] & 0x3f) | 0x80; // RFC 4122 variant
  const h = [...b].map((x) => x.toString(16).padStart(2, "0")).join("");
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}

function storedId(storage, key) {
  let id = storage.getItem(key);
  if (!id) {
    id = uuid();
    storage.setItem(key, id);
  }
  return id;
}

export class AdApi {
  constructor(base = API_BASE) {
    this.base = base;
    this.visitor = storedId(localStorage, "adbandit.visitor");
    this.session = storedId(sessionStorage, "adbandit.session");
  }

  async #post(path, body, { keepalive = false } = {}) {
    const response = await fetch(this.base + path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ u: this.visitor, ...body }),
      keepalive, // lets the request finish even if the tab is being hidden or closed
    });
    if (!response.ok) throw new Error(`${path}: ${response.status}`);
    return response.json();
  }

  /** Ads for the given sides, in the shape AdSlots expects: {[side]: Ad}. */
  async nextAds({ sides, showing, previous = {} }) {
    const other = Object.values(showing)[0];
    // The photos on screen now: the new ads use other ones.
    const onScreen = [...Object.values(showing), ...Object.values(previous)].map((ad) => ad.photo).filter(Boolean);
    const data = await this.#post("/api/slots", {
      s: this.session,
      sides,
      ...(other ? { showing: other.arm } : {}),
      ...(onScreen.length ? { avoid_photos: onScreen } : {}),
    });
    this.experiment = data.experiment;
    return Object.fromEntries(
      data.ads.map((ad) => [
        ad.side,
        {
          creative: CREATIVE_BASE + ad.src,
          href: ad.href,
          label: ad.label,
          arm: ad.arm,
          photo: ad.photo,
          impressionId: ad.impression_id,
        },
      ]),
    );
  }

  dismiss(ad) {
    return this.#post("/api/dismiss", { impression_id: ad.impressionId }, { keepalive: true }).catch(warn);
  }

  pause(ads) {
    return this.#windows("/api/pause", ads);
  }

  resume(ads) {
    return this.#windows("/api/resume", ads);
  }

  /** The page is closing. sendBeacon is the one request a browser reliably sends during unload. */
  leave(ads) {
    if (!ads.length) return;
    const body = JSON.stringify({ u: this.visitor, impression_ids: ads.map((ad) => ad.impressionId) });
    navigator.sendBeacon(this.base + "/api/leave", body);
  }

  #windows(path, ads) {
    if (!ads.length) return Promise.resolve();
    return this.#post(path, { impression_ids: ads.map((ad) => ad.impressionId) }, { keepalive: true }).catch(warn);
  }

  async stats() {
    const response = await fetch(`${this.base}/api/stats`);
    if (!response.ok) throw new Error(`stats: ${response.status}`);
    return response.json();
  }
}

function warn(error) {
  console.warn(error);
}
