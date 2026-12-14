// Sole Runner: a small endless runner drawn on a canvas.
//
// A sneaker runs along a running track and jumps over cones, hurdles and puddles. Hold the jump
// key for a higher jump. The track speeds up as you go. Everything is drawn with canvas shapes,
// so there are no image assets.
//
// The game pauses itself while the tab is hidden (for example after clicking an ad), and waits for
// a key press when you come back, so you don't crash while looking at another tab.

const W = 640; // logical size; the canvas is scaled to fit its box
const H = 240;
const GROUND = 196; // y of the track surface
const GRAVITY = 2400;
const JUMP_VELOCITY = -760;
const JUMP_CUT = -320; // releasing the key early caps the upward speed here
const START_SPEED = 330;
const MAX_SPEED = 780;
const ACCELERATION = 7; // px/s gained per second

const OBSTACLES = [
  { kind: "cone", w: 22, h: 32, weight: 4 },
  { kind: "cones", w: 46, h: 32, weight: 2 },
  { kind: "hurdle", w: 26, h: 48, weight: 2 },
  { kind: "puddle", w: 60, h: 8, weight: 2 },
];

// A night run: dark sky, moon and stars, a floodlit track.
const COLORS = {
  skyTop: "#0b1220",
  skyBottom: "#1b2740",
  moon: "#e9e4cf",
  star: "#c9d3e6",
  hillFar: "#1c2c36",
  hillNear: "#22392f",
  track: "#9a3f22",
  trackEdge: "#7a2f18",
  lane: "#d9a58f",
  cone: "#e76624",
  coneStripe: "#f2f2f2",
  hurdle: "#338ced",
  hurdleLegs: "#9c9c9c",
  puddle: "#3d6a94",
  shoe: "#6aabf1", // sky blue upper
  shoeAccent: "#00a888",
  laces: "#2b2d42",
  sole: "#ffffff",
  text: "#efefef",
  muted: "#9c9c9c",
  overlay: "rgba(25, 25, 25, 0.88)",
};

// Fixed star positions (x, y, size) so the sky doesn't flicker between frames.
const STARS = Array.from({ length: 40 }, (_, i) => [
  (i * 151) % W,
  8 + ((i * 67) % 110),
  i % 7 === 0 ? 1.6 : 1,
]);

export class SoleRunner {
  constructor(canvas, { onScore } = {}) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.onScore = onScore;
    this.best = Number(localStorage.getItem("soleRunner.best") || 0);
    this.state = "ready"; // ready | running | paused | over
    this.reset();
    this.#bindInput();
    this.#resize();
    new ResizeObserver(() => this.#resize()).observe(canvas);
    document.addEventListener("visibilitychange", () => {
      if (document.hidden && this.state === "running") this.state = "paused";
    });
    this.last = performance.now();
    requestAnimationFrame((t) => this.#frame(t));
  }

  reset() {
    this.player = { x: 72, y: GROUND, vy: 0, onGround: true, holding: false };
    this.speed = START_SPEED;
    this.distance = 0;
    this.obstacles = [];
    this.nextGap = 420;
    this.scenery = 0;
  }

  get score() {
    return Math.floor(this.distance / 12);
  }

  // --- input ------------------------------------------------------------------------------

  #bindInput() {
    const isJumpKey = (e) => e.code === "Space" || e.code === "ArrowUp" || e.code === "KeyW";
    window.addEventListener("keydown", (e) => {
      if (!isJumpKey(e)) return;
      if (e.target instanceof HTMLButtonElement || e.target instanceof HTMLAnchorElement) return;
      e.preventDefault(); // Space would scroll the page
      if (!e.repeat) this.#press();
    });
    window.addEventListener("keyup", (e) => isJumpKey(e) && this.#release());
    this.canvas.addEventListener("pointerdown", (e) => {
      e.preventDefault();
      this.#press();
    });
    window.addEventListener("pointerup", () => this.#release());
  }

  #press() {
    if (this.state === "ready" || this.state === "over") {
      if (this.state === "over") this.reset();
      this.state = "running";
    } else if (this.state === "paused") {
      this.state = "running";
      return; // the key that unpauses shouldn't also jump
    }
    const p = this.player;
    p.holding = true;
    if (p.onGround) {
      p.vy = JUMP_VELOCITY;
      p.onGround = false;
    }
  }

  #release() {
    const p = this.player;
    p.holding = false;
    if (p.vy < JUMP_CUT) p.vy = JUMP_CUT;
  }

  // --- simulation -------------------------------------------------------------------------

  #frame(t) {
    const dt = Math.min(0.05, (t - this.last) / 1000);
    this.last = t;
    if (this.state === "running") this.#update(dt);
    this.#draw();
    requestAnimationFrame((t2) => this.#frame(t2));
  }

  #update(dt) {
    this.speed = Math.min(MAX_SPEED, this.speed + ACCELERATION * dt);
    const dx = this.speed * dt;
    this.distance += dx;
    this.scenery += dx;

    const p = this.player;
    if (!p.onGround) {
      p.vy += GRAVITY * dt;
      p.y += p.vy * dt;
      if (p.y >= GROUND) {
        p.y = GROUND;
        p.vy = 0;
        p.onGround = true;
      }
    }

    for (const o of this.obstacles) o.x -= dx;
    this.obstacles = this.obstacles.filter((o) => o.x + o.w > -20);
    this.nextGap -= dx;
    if (this.nextGap <= 0) this.#spawn();

    if (this.obstacles.some((o) => this.#hits(o))) {
      this.state = "over";
      if (this.score > this.best) {
        this.best = this.score;
        localStorage.setItem("soleRunner.best", String(this.best));
      }
    }
    this.onScore?.(this.score);
  }

  #spawn() {
    const total = OBSTACLES.reduce((s, o) => s + o.weight, 0);
    let pick = Math.random() * total;
    const type = OBSTACLES.find((o) => (pick -= o.weight) < 0) ?? OBSTACLES[0];
    this.obstacles.push({ ...type, x: W + 10 });
    // Gaps scale with speed so every pattern stays jumpable.
    const minGap = this.speed * 0.62 + type.w;
    this.nextGap = minGap + Math.random() * 380;
  }

  #hits(o) {
    const p = this.player;
    const box = { x: p.x + 6, y: p.y - 24, w: 34, h: 22 }; // a little forgiving
    const top = GROUND - o.h;
    if (o.kind === "puddle") {
      // A puddle only catches you if you're on the ground over it.
      return p.y >= GROUND - 1 && box.x + box.w > o.x + 10 && box.x < o.x + o.w - 10;
    }
    return box.x < o.x + o.w - 3 && box.x + box.w > o.x + 3 && box.y + box.h > top + 3;
  }

  // --- drawing ----------------------------------------------------------------------------

  #resize() {
    const dpr = window.devicePixelRatio || 1;
    const width = this.canvas.clientWidth || W;
    this.canvas.width = Math.round(width * dpr);
    this.canvas.height = Math.round((width * H * dpr) / W);
    this.scale = this.canvas.width / W;
  }

  #draw() {
    const c = this.ctx;
    c.setTransform(this.scale, 0, 0, this.scale, 0, 0);
    this.#drawBackground(c);
    for (const o of this.obstacles) this.#drawObstacle(c, o);
    this.#drawShoe(c);
    this.#drawHud(c);
  }

  #drawBackground(c) {
    const sky = c.createLinearGradient(0, 0, 0, GROUND);
    sky.addColorStop(0, COLORS.skyTop);
    sky.addColorStop(1, COLORS.skyBottom);
    c.fillStyle = sky;
    c.fillRect(0, 0, W, H);

    // Stars drift very slowly; the moon stays put.
    c.fillStyle = COLORS.star;
    for (const [x, y, size] of STARS) {
      const sx = (((x - this.scenery * 0.02) % W) + W) % W;
      c.fillRect(sx, y, size, size);
    }
    c.fillStyle = COLORS.moon;
    c.beginPath();
    c.arc(520, 56, 22, 0, Math.PI * 2);
    c.fill();
    c.fillStyle = sky; // a second circle filled with the sky turns it into a crescent
    c.beginPath();
    c.arc(530, 50, 19, 0, Math.PI * 2);
    c.fill();

    this.#hills(c, COLORS.hillFar, 0.15, 150, 18, 0.011);
    this.#hills(c, COLORS.hillNear, 0.35, 168, 14, 0.019);

    // The track: surface, edge, and lane lines that scroll with the run.
    c.fillStyle = COLORS.track;
    c.fillRect(0, GROUND, W, H - GROUND);
    c.fillStyle = COLORS.trackEdge;
    c.fillRect(0, GROUND, W, 3);
    c.strokeStyle = COLORS.lane;
    c.lineWidth = 2;
    c.setLineDash([26, 18]);
    c.lineDashOffset = this.scenery % 44;
    for (const y of [GROUND + 16, GROUND + 32]) {
      c.beginPath();
      c.moveTo(0, y);
      c.lineTo(W, y);
      c.stroke();
    }
    c.setLineDash([]);
  }

  #hills(c, color, parallax, base, amp, freq) {
    const shift = this.scenery * parallax;
    c.fillStyle = color;
    c.beginPath();
    c.moveTo(0, GROUND);
    for (let x = 0; x <= W; x += 8) {
      const u = (x + shift) * freq;
      c.lineTo(x, base - amp * (Math.sin(u) + 0.5 * Math.sin(u * 2.3 + 1)));
    }
    c.lineTo(W, GROUND);
    c.closePath();
    c.fill();
  }

  #drawObstacle(c, o) {
    const top = GROUND - o.h;
    if (o.kind === "cone" || o.kind === "cones") {
      const n = o.kind === "cone" ? 1 : 2;
      const cw = o.w / n;
      for (let i = 0; i < n; i++) {
        const x = o.x + i * cw;
        c.fillStyle = COLORS.cone;
        c.beginPath();
        c.moveTo(x + cw / 2, top);
        c.lineTo(x + cw - 2, GROUND - 4);
        c.lineTo(x + 2, GROUND - 4);
        c.closePath();
        c.fill();
        c.fillStyle = COLORS.coneStripe;
        c.fillRect(x + cw * 0.3, top + o.h * 0.45, cw * 0.4, 4);
        c.fillStyle = COLORS.cone;
        c.fillRect(x, GROUND - 4, cw, 4);
      }
    } else if (o.kind === "hurdle") {
      c.fillStyle = COLORS.hurdle;
      c.fillRect(o.x, top, o.w, 7); // bar
      c.fillStyle = COLORS.coneStripe;
      c.fillRect(o.x + o.w / 2 - 3, top, 6, 7);
      c.fillStyle = COLORS.hurdleLegs;
      c.fillRect(o.x + 2, top + 7, 3, o.h - 7); // legs
      c.fillRect(o.x + o.w - 5, top + 7, 3, o.h - 7);
    } else {
      c.fillStyle = COLORS.puddle;
      c.beginPath();
      c.ellipse(o.x + o.w / 2, GROUND + 3, o.w / 2, 5, 0, 0, Math.PI * 2);
      c.fill();
    }
  }

  #drawShoe(c) {
    const p = this.player;
    const running = this.state === "running" && p.onGround;
    const bob = running ? Math.sin(this.distance / 14) * 1.5 : 0;
    const tilt = p.onGround ? 0 : Math.max(-0.35, Math.min(0.25, p.vy / 2400));
    c.save();
    c.translate(p.x + 22, p.y + bob);
    c.rotate(tilt);
    // sole
    c.fillStyle = COLORS.sole;
    c.beginPath();
    c.roundRect(-22, -7, 46, 7, 3);
    c.fill();
    c.strokeStyle = "#d0d0d0";
    c.lineWidth = 1;
    c.stroke();
    // upper
    c.fillStyle = COLORS.shoe;
    c.beginPath();
    c.moveTo(-20, -7);
    c.lineTo(-20, -24);
    c.quadraticCurveTo(-18, -30, -10, -30);
    c.lineTo(-4, -30);
    c.quadraticCurveTo(4, -22, 16, -17);
    c.quadraticCurveTo(24, -14, 23, -7);
    c.closePath();
    c.fill();
    // accent stripe and laces
    c.strokeStyle = COLORS.shoeAccent;
    c.lineWidth = 3;
    c.beginPath();
    c.moveTo(-14, -11);
    c.quadraticCurveTo(0, -16, 14, -11);
    c.stroke();
    c.strokeStyle = COLORS.laces;
    c.lineWidth = 1.5;
    for (let i = 0; i < 3; i++) {
      c.beginPath();
      c.moveTo(-4 + i * 5, -27 + i * 3);
      c.lineTo(1 + i * 5, -24 + i * 3);
      c.stroke();
    }
    c.restore();
  }

  #drawHud(c) {
    c.fillStyle = COLORS.text;
    c.font = "600 14px system-ui, sans-serif";
    c.textAlign = "right";
    c.fillText(String(this.score).padStart(5, "0"), W - 14, 24);
    c.fillStyle = COLORS.muted;
    c.font = "12px system-ui, sans-serif";
    c.fillText(`best ${String(this.best).padStart(5, "0")}`, W - 14, 42);

    const message = {
      ready: "Press Space or tap to run",
      paused: "Paused · press Space or tap to keep running",
      over: "Game over · press Space or tap to run again",
    }[this.state];
    if (message) {
      c.textAlign = "center";
      c.fillStyle = COLORS.overlay;
      c.beginPath();
      c.roundRect(W / 2 - 170, 70, 340, 40, 8);
      c.fill();
      c.fillStyle = COLORS.text;
      c.font = "600 15px system-ui, sans-serif";
      c.fillText(message, W / 2, 95);
    }
  }
}
