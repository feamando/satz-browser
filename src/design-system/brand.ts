/*
  Satz brand marks: wordmark and icon, drawn to <canvas>.
  Spec: docs/design/DESIGN_SYSTEM.md section 3 (Logo).

  The dither is generated, never an image file, so it stays crisp at any DPR.
  Always await fontsReady() before the first draw, or the S renders in Georgia.
*/

export type WordmarkVariant = "backdrop" | "offset" | "grain";
export type MarkTheme = "light" | "dark";

/** Dither stops, deep purple to light grey (the "lock screen" ramp). */
export const DITHER_STOPS = [
  "#3f2775", "#5b3f99", "#8466c2", "#ad95de", "#cdbdec", "#ddd6e8", "#e7e5eb",
] as const;

const BAYER4 = [0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5];
const INK = { light: "#1f1b22", dark: "#f4f1f8" } as const;
const font = (px: number) => `700 ${px}px Besley, Georgia, serif`;

/** Disc geometry in cap-height units, relative to the centre of the S. */
const WORDMARK: Record<WordmarkVariant, { r: number; ox: number; oy: number; grain: number }> = {
  backdrop: { r: 1.02, ox: 0, oy: 0, grain: 25 },
  offset: { r: 0.92, ox: -0.26, oy: -0.24, grain: 23 },
  grain: { r: 1.12, ox: 0.02, oy: 0, grain: 36 },
};

export function fontsReady(): Promise<unknown> {
  return document.fonts.load(font(40));
}

function prepare(cv: HTMLCanvasElement, w: number, h: number): CanvasRenderingContext2D {
  const k = Math.max(2, window.devicePixelRatio || 1);
  cv.width = Math.ceil(w * k);
  cv.height = Math.ceil(h * k);
  cv.style.width = `${w}px`;
  cv.style.height = `${h}px`;
  const g = cv.getContext("2d")!;
  g.setTransform(k, 0, 0, k, 0, 0);
  g.clearRect(0, 0, w, h);
  return g;
}

/** v0.45 progress options: `fill` 0..1 share of lit dots (centre first, Bayer order), `dissolve` 0..1 (outer rings
 * first), `unlit` colour for dots not lit yet (the `--dot` token, read by the caller). */
export interface DiscProgressOpts {
  fill?: number;
  dissolve?: number;
  unlit?: string;
}

const clamp01 = (v: number) => Math.min(1, Math.max(0, v));

/** Ordered-dither dot disc. Gradient runs along `angleRad` (default top-left purple to bottom-right grey). */
function drawDisc(
  g: CanvasRenderingContext2D,
  cx: number,
  cy: number,
  r: number,
  step: number,
  angleRad = Math.PI * 0.25,
  wavePhase = 0,
  o: DiscProgressOpts = {},
): void {
  const n = Math.ceil((2 * r) / step);
  const x0 = cx - r;
  const y0 = cy - r;
  const ux = Math.cos(angleRad);
  const uy = Math.sin(angleRad);
  const hasWave = wavePhase !== 0;
  const fill = o.fill === undefined ? 1 : o.fill;
  const dis = o.dissolve ?? 0;
  for (let gy = 0; gy < n; gy++) {
    for (let gx = 0; gx < n; gx++) {
      const x = x0 + (gx + 0.5) * step;
      const y = y0 + (gy + 0.5) * step;
      const d = Math.hypot(x - cx, y - cy) / r;
      if (d > 0.98) continue;
      const threshold = (BAYER4[(gy % 4) * 4 + (gx % 4)] + 0.5) / 16;
      // Lighting order: centre first, Bayer order inside each ring.
      const score = 0.62 * d + 0.36 * threshold;
      const lit = fill >= 0.999 || score < fill;
      const alpha = dis > 0 ? 1 - clamp01((dis * 1.6 - (1 - score)) / 0.6) : 1;
      if (alpha <= 0) continue;
      let rad: number;
      if (lit) {
        const proj = ((x - cx) * ux + (y - cy) * uy) / (2 * r) + 0.5;
        const ripple = hasWave ? 0.14 * Math.sin(d * 6.5 - wavePhase * 2.0) : 0;
        const t = clamp01((proj + ripple) * 1.3 - 0.28);
        const v = t * (DITHER_STOPS.length - 1);
        const i = Math.floor(v);
        const pulse = hasWave ? 0.88 + 0.22 * (0.5 + 0.5 * Math.sin(wavePhase * 1.6 - d * 5.0)) : 1;
        rad = step * 0.42 * pulse;
        if (d > 0.9) rad *= 1 - (d - 0.9) * 5;
        g.fillStyle = DITHER_STOPS[Math.min(DITHER_STOPS.length - 1, v - i > threshold ? i + 1 : i)];
      } else {
        if (!o.unlit) continue;
        rad = step * 0.2;
        g.fillStyle = o.unlit;
      }
      rad *= 1 - dis * 0.5;
      g.globalAlpha = alpha;
      g.beginPath();
      g.arc(x, y, Math.max(0.35, rad), 0, Math.PI * 2);
      g.fill();
    }
  }
  g.globalAlpha = 1;
}

/**
 * "Satz" set as one word with the dither disc behind the S.
 * height = font size in px (sidebar 22, header 42+). Canvas sizes itself.
 */
export function drawWordmark(
  cv: HTMLCanvasElement,
  opts: { height: number; theme: MarkTheme; variant?: WordmarkVariant },
): void {
  const v = WORDMARK[opts.variant ?? "backdrop"];
  const fs = opts.height;
  const m = document.createElement("canvas").getContext("2d")!;
  m.font = font(fs);
  const mS = m.measureText("S");
  const word = m.measureText("Satz");
  const capH = mS.actualBoundingBoxAscent;
  const r = v.r * capH;
  const dx = mS.width / 2 + v.ox * capH;
  const dy = -capH / 2 + v.oy * capH;
  const x0 = Math.max(2, r - dx + 2);
  const base = Math.max(capH + 2, r - dy + 2);
  const w = Math.ceil(x0 + word.width + 3);
  const h = Math.ceil(Math.max(base + word.actualBoundingBoxDescent, base + dy + r) + 2);
  const g = prepare(cv, w, h);

  drawDisc(g, x0 + dx, base + dy, r, Math.max(1.3, (2 * r) / v.grain));

  g.font = font(fs);
  g.textBaseline = "alphabetic";
  g.lineJoin = "round";
  // Knock a gap out of the dots around the letters. Dark theme: no outline on the S.
  g.globalCompositeOperation = "destination-out";
  g.lineWidth = Math.max(1.4, fs * 0.08);
  g.strokeText("atz", x0 + word.width - m.measureText("atz").width, base);
  if (opts.theme === "light") g.strokeText("S", x0, base);
  g.globalCompositeOperation = "source-over";
  g.fillStyle = INK[opts.theme];
  g.fillText("Satz", x0, base);
}

/** App icon / favicon: dither disc with a solid white S, no outline. */
export function drawIcon(cv: HTMLCanvasElement, opts: { size: number; tile?: boolean }): void {
  const px = opts.size;
  const g = prepare(cv, px, px);
  const c = px / 2;
  let r = c;
  if (opts.tile) {
    g.fillStyle = "#141218";
    g.beginPath();
    g.roundRect(0, 0, px, px, px * 0.23);
    g.fill();
    r = px * 0.39;
  }
  drawDisc(g, c, c, r, Math.max(1.2, (2 * r) / (px < 24 ? 11 : 21)));
  g.font = font(r * 1.42);
  g.textAlign = "center";
  g.textBaseline = "alphabetic";
  const s = g.measureText("S");
  g.fillStyle = "#ffffff";
  g.fillText("S", c, c + (s.actualBoundingBoxAscent - s.actualBoundingBoxDescent) / 2);
}

function drawDiscS(g: CanvasRenderingContext2D, c: number, r: number, theme: MarkTheme, alpha: number): void {
  if (alpha <= 0) return;
  g.save();
  g.globalAlpha = alpha;
  g.font = font(r * 1.38);
  g.textAlign = "center";
  g.textBaseline = "alphabetic";
  g.lineJoin = "round";
  const s = g.measureText("S");
  const yBase = c + (s.actualBoundingBoxAscent - s.actualBoundingBoxDescent) / 2;
  if (theme === "light") {
    g.globalCompositeOperation = "destination-out";
    g.lineWidth = Math.max(1.8, r * 0.14);
    g.strokeText("S", c, yBase);
    g.globalCompositeOperation = "source-over";
  }
  g.fillStyle = INK[theme];
  g.fillText("S", c, yBase);
  g.restore();
}

export interface DitherProgressOptions {
  size: number;
  theme: MarkTheme;
  /** Reduced motion: no ripple, no easing, no dissolve; the disc redraws once per call. */
  reduced: () => boolean;
  /** Fill easing time constant (ms); the `--dur-3` token / 3. */
  tauMs: () => number;
  /** Ripple period (ms); the `--dur-pulse` token. */
  pulseMs: () => number;
  /** Dissolve duration (ms); the `--dur-3` token. */
  dissolveMs: () => number;
  /** Colour of dots not lit yet; the `--dot` token. */
  unlit: () => string;
}

export interface DitherProgressController {
  /** Target share of lit dots (0..1); the drawn fill eases towards it. */
  setFill(v: number): void;
  /** True while a row runs: the ripple plays. */
  setActive(on: boolean): void;
  /** Outer rings first, over `dissolveMs`. */
  dissolve(): void;
  stop(): void;
  /** Current drawn and target fill (probe and tests). */
  readonly fill: number;
  readonly target: number;
  readonly looping: boolean;
}

/**
 * v0.45 unlock disc (Direction A): the brand disc with the S whose dots light up, centre first in Bayer order, as
 * real unlock rows settle. One `requestAnimationFrame` loop runs only while a row runs, the fill eases or the disc
 * dissolves, and never while the document is hidden.
 */
export function startDitherProgress(cv: HTMLCanvasElement, opts: DitherProgressOptions): DitherProgressController {
  const px = opts.size;
  const c = px / 2;
  const r = px * 0.47;
  const step = Math.max(1.5, (2 * r) / (px < 40 ? 11 : 19));
  let target = 0;
  let shown = 0;
  let active = false;
  let dissolveAt = 0;
  let dissolve = 0;
  let dissolving = false;
  let rafId = 0;
  let last = 0;
  let stopped = false;
  const t0 = performance.now();

  const draw = (nowMs: number) => {
    const g = prepare(cv, px, px);
    const anim = active && !opts.reduced();
    const secs = Math.max(0, (nowMs - t0) / 1000);
    // Pulse term period equals the --dur-pulse token: sin(wave * 1.6 - ...) with wave = secs * 2pi / (1.6 * T).
    const pulse = Math.max(1, opts.pulseMs());
    const wave = anim ? (secs * 2 * Math.PI * 1000) / (1.6 * pulse) : 0;
    const angle = Math.PI * 0.25 + (anim ? secs * 0.6 : 0);
    drawDisc(g, c, c, r, step, angle, wave, { fill: shown, dissolve, unlit: opts.unlit() });
    drawDiscS(g, c, r, opts.theme, 1 - dissolve);
    cv.dataset.fill = shown.toFixed(3);
  };

  const needsLoop = () =>
    !stopped && !opts.reduced() && (active || shown !== target || (dissolving && dissolve < 1));

  const frame = (nowMs: number) => {
    rafId = 0;
    if (stopped) return;
    const dt = Math.max(0, nowMs - last);
    last = nowMs;
    const tau = Math.max(1, opts.tauMs());
    shown += (target - shown) * (1 - Math.exp(-dt / tau));
    if (Math.abs(target - shown) < 0.002) shown = target;
    if (dissolving) dissolve = clamp01((nowMs - dissolveAt) / Math.max(1, opts.dissolveMs()));
    draw(nowMs);
    if (needsLoop() && !document.hidden) rafId = window.requestAnimationFrame(frame);
  };

  const kick = () => {
    if (stopped) return;
    if (opts.reduced()) {
      shown = target;
      if (dissolving) dissolve = 1;
      draw(performance.now());
      return;
    }
    if (!rafId && !document.hidden) {
      last = performance.now();
      rafId = window.requestAnimationFrame(frame);
    }
  };

  const onVisibility = () => {
    if (!document.hidden) kick();
  };
  document.addEventListener("visibilitychange", onVisibility);

  draw(t0);
  void fontsReady().then(() => {
    if (!stopped) draw(performance.now());
  });

  return {
    setFill(v: number) {
      const next = clamp01(v);
      if (next === target) return;
      target = next;
      kick();
    },
    setActive(on: boolean) {
      if (on === active) return;
      active = on;
      if (on) kick();
      else draw(performance.now());
    },
    dissolve() {
      target = 1;
      shown = 1;
      active = false;
      dissolving = true;
      dissolveAt = performance.now();
      kick();
    },
    stop() {
      stopped = true;
      if (rafId) window.cancelAnimationFrame(rafId);
      rafId = 0;
      document.removeEventListener("visibilitychange", onVisibility);
    },
    get fill() {
      return shown;
    },
    get target() {
      return target;
    },
    get looping() {
      return rafId !== 0;
    },
  };
}
