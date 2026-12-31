// Jiv v1.20.0 — Real-time 3D J Emblem (Three.js GLB), Live Interactive 3D Icons
// (CSS 3D tilt + specular shine + 12-frame Blender turntable sprite scrubbing via 1 shared rAF),
// and Jarvis-only Technical Nerves neural/circuit background canvas + 3D glassy parallax.

import * as THREE from "./vendor/three/three.module.min.js";
import { GLTFLoader } from "./vendor/three/GLTFLoader.js";

const REDUCED_MQ = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)");
function isReduced() {
  return document.documentElement.dataset.reduceEffects === "1" || !!(REDUCED_MQ && REDUCED_MQ.matches);
}
function currentTheme() {
  return document.documentElement.dataset.theme || "ivory";
}
function fallbackIconSrc() {
  const t = currentTheme();
  return t === "jarvis" ? "/static/icon-cyan.png" : (t === "ivory" || t === "light") ? "/static/icon-ivory.png" : "/static/icon.png";
}

const liveState = {
  orb: "idle",
  level: 0,
  pointerX: 0.5,
  pointerY: 0.5,
  mousePxX: -999,
  mousePxY: -999,
  lastClickX: -999,
  lastClickY: -999,
  lastClickAt: 0,
};

window.addEventListener("jiv:orb-state", (ev) => {
  const d = (ev && ev.detail) || {};
  if (d.state) liveState.orb = d.state;
  if (typeof d.level === "number") liveState.level = Math.max(0, Math.min(1, d.level));
});

// ═════════════════════════════════════════════════════════════════════════════
// PART A: Real-time 3D J Emblem (Three.js + local jiv-emblem.glb)
// ═════════════════════════════════════════════════════════════════════════════
const LOGO_INSTANCES = new Set();
let glbPromise = null;
let webglSupported = null;

function checkWebGL() {
  if (webglSupported !== null) return webglSupported;
  try {
    const c = document.createElement("canvas");
    const gl = c.getContext("webgl2", { alpha: true }) || c.getContext("webgl", { alpha: true });
    webglSupported = !!gl;
    if (gl && gl.getExtension) {
      const ext = gl.getExtension("WEBGL_lose_context");
      if (ext) ext.loseContext();
    }
  } catch {
    webglSupported = false;
  }
  return webglSupported;
}

function loadEmblemGLB() {
  if (!glbPromise) {
    glbPromise = new Promise((resolve, reject) => {
      const loader = new GLTFLoader();
      loader.load("/static/models/jiv-emblem.glb", (g) => resolve(g.scene), undefined, reject);
    });
  }
  return glbPromise;
}

function applyThemeMaterials(root, theme, hoverAmt, orbState, level) {
  const isJarvis = theme === "jarvis";
  const isLight = theme === "ivory" || theme === "light";
  const activeBoost = orbState === "listening" || orbState === "speaking"
    ? 0.65 + level * 1.6
    : orbState === "thinking" ? 0.85 : 0;

  root.traverse((obj) => {
    if (!obj.isMesh || !obj.material) return;
    const mat = obj.material;
    const name = (obj.name || mat.name || "").toLowerCase();
    if (name.includes("plate")) {
      if (isLight) {
        mat.color.setHex(0xe5e1d8);
        mat.metalness = 0.42;
        mat.roughness = 0.32;
      } else if (isJarvis) {
        mat.color.setHex(0x102235);
        mat.metalness = 0.82;
        mat.roughness = 0.28;
      } else {
        mat.color.setHex(0x1b1d22);
        mat.metalness = 0.80;
        mat.roughness = 0.32;
      }
    } else if (name.includes("ring") || name.includes("glow")) {
      mat.color.setHex(isJarvis ? 0x00e5ff : 0xff2228);
      if (mat.emissive) {
        mat.emissive.setHex(isJarvis ? 0x00d8ff : 0xff1a22);
        mat.emissiveIntensity = 1.6 + hoverAmt * 1.4 + activeBoost * 1.5;
      }
    } else {
      if (isJarvis) {
        mat.color.setHex(0x00bfe0);
        mat.metalness = 0.72;
        mat.roughness = 0.24;
        if (mat.emissive) {
          mat.emissive.setHex(0x00aacc);
          mat.emissiveIntensity = 0.32 + hoverAmt * 0.25 + activeBoost * 0.2;
        }
      } else {
        // Oxblood metal with a low, deep-red emission; the outer bloom carries the vivid light.
        mat.color.setHex(0x8d0c14);
        mat.metalness = 0.62;
        mat.roughness = 0.26;
        if (mat.emissive) {
          mat.emissive.setHex(0x7a0a0f);
          mat.emissiveIntensity = 0.45 + hoverAmt * 0.35 + activeBoost * 0.30;
        }
      }
    }
  });
}

class LiveLogo3D {
  constructor(slot) {
    this.slot = slot;
    this.size = Number(slot.dataset.size || 38);
    this.role = slot.dataset.logo3d || "sidebar";
    this.visible = true;
    this.hovered = false;
    this.hoverAmt = 0;
    this.spinVel = 0;
    this.spinAngle = 0;
    this.rotX = 0;
    this.rotY = 0;
    this.disposed = false;
    this.ready = false;
    this.lastRenderMs = 0;

    slot.style.width = this.size + "px";
    slot.style.height = this.size + "px";
    if (!slot.hasAttribute("tabindex")) slot.setAttribute("tabindex", "0");
    if (!slot.hasAttribute("role")) slot.setAttribute("role", "button");
    if (!slot.hasAttribute("aria-label")) slot.setAttribute("aria-label", "Jiv 3D logo");

    let fb = slot.querySelector("img.jlogo3d-fallback");
    if (!fb) {
      fb = document.createElement("img");
      fb.className = "jlogo3d-fallback";
      fb.alt = "";
      fb.src = fallbackIconSrc();
      slot.appendChild(fb);
    }
    this.fallback = fb;

    this.pulseEl = document.createElement("span");
    this.pulseEl.className = "jlogo3d-pulse";
    slot.appendChild(this.pulseEl);

    slot.addEventListener("pointerenter", () => { this.hovered = true; });
    slot.addEventListener("pointerleave", () => { this.hovered = false; });
    slot.addEventListener("focus", () => { this.hovered = true; });
    slot.addEventListener("blur", () => { this.hovered = false; });
    slot.addEventListener("click", () => this.triggerPulse());
    slot.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); this.triggerPulse(); }
    });

    if (typeof IntersectionObserver !== "undefined") {
      this.io = new IntersectionObserver((entries) => {
        for (const e of entries) this.visible = e.isIntersecting;
      }, { threshold: 0.05 });
      this.io.observe(slot);
    }

    if (checkWebGL()) this.initWebGL();
    LOGO_INSTANCES.add(this);
  }

  triggerPulse() {
    this.spinVel = Math.PI * 4.2;
    this.pulseEl.classList.remove("firing");
    void this.pulseEl.offsetWidth;
    this.pulseEl.classList.add("firing");
    window.dispatchEvent(new CustomEvent("jiv:logo-click", { detail: { role: this.role } }));
  }

  async initWebGL() {
    try {
      const canvas = document.createElement("canvas");
      canvas.className = "jlogo3d-canvas";
      canvas.addEventListener("webglcontextlost", (e) => {
        e.preventDefault();
        this.slot.classList.remove("jlogo3d-live");
      });

      const renderer = new THREE.WebGLRenderer({ canvas, alpha: true, antialias: true, powerPreference: "low-power" });
      renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
      renderer.setSize(this.size, this.size, false);
      renderer.setClearColor(0x000000, 0);
      renderer.toneMapping = THREE.ACESFilmicToneMapping;
      renderer.toneMappingExposure = 1.18;

      const scene = new THREE.Scene();
      const camera = new THREE.PerspectiveCamera(34, 1, 0.1, 20);
      camera.position.set(0, 0, 4.55);

      const amb = new THREE.AmbientLight(0xffffff, 0.85);
      const key = new THREE.DirectionalLight(0xfff6f4, 2.2);
      key.position.set(2.4, 2.2, 3.6);
      const rim = new THREE.PointLight(0xff2a32, 3.2, 12);
      rim.position.set(-2.2, -1.2, 2.4);
      const fill = new THREE.DirectionalLight(0xdce8ff, 0.9);
      fill.position.set(-2.6, 1.4, 2.0);
      scene.add(amb, key, rim, fill);

      const template = await loadEmblemGLB();
      if (this.disposed) { renderer.dispose(); return; }
      const model = template.clone(true);
      model.traverse((o) => { if (o.isMesh && o.material) o.material = o.material.clone(); });
      model.rotation.x = Math.PI / 2;
      const pivot = new THREE.Group();
      pivot.add(model);
      scene.add(pivot);

      this.canvas = canvas;
      this.renderer = renderer;
      this.scene = scene;
      this.camera = camera;
      this.pivot = pivot;
      this.model = model;
      this.keyLight = key;
      this.rimLight = rim;

      this.slot.insertBefore(canvas, this.pulseEl);
      this.ready = true;
      this.renderStaticOrLive(performance.now(), true);
    } catch {
      this.slot.classList.remove("jlogo3d-live");
    }
  }

  renderStaticOrLive(now, force = false) {
    if (!this.ready || this.disposed) return;
    if (!this.slot.isConnected) { this.dispose(); return; }
    const fallbackSrc = fallbackIconSrc();
    if (this.fallback.getAttribute("src") !== fallbackSrc) this.fallback.src = fallbackSrc;

    if (isReduced()) {
      this.slot.classList.remove("jlogo3d-live");
      return;
    }
    if (!force && (!this.visible || document.hidden)) return;

    const active = this.hovered || this.spinVel > 0.05 || liveState.orb !== "idle";
    const minDt = active ? 16 : 33;
    const dtMs = now - this.lastRenderMs;
    if (!force && dtMs < minDt) return;
    this.lastRenderMs = now;
    const dt = Math.min(0.05, Math.max(0.008, dtMs / 1000));

    this.slot.classList.add("jlogo3d-live");
    this.hoverAmt += ((this.hovered ? 1 : 0) - this.hoverAmt) * Math.min(1, dt * 10);

    if (this.spinVel > 0.001) {
      this.spinAngle += this.spinVel * dt;
      this.spinVel *= Math.pow(0.04, dt);
    } else {
      this.spinVel = 0;
      this.spinAngle %= Math.PI * 2;
      this.spinAngle *= Math.pow(0.08, dt);
    }

    const t = now * 0.001;
    const curX = (liveState.pointerX - 0.5) * 0.65;
    const curY = (liveState.pointerY - 0.5) * 0.55;
    const idleY = Math.sin(t * 0.9) * 0.24;
    const idleX = Math.cos(t * 0.7) * 0.10;
    const voicePulse = liveState.orb === "listening" || liveState.orb === "speaking"
      ? 1 + liveState.level * 0.14
      : liveState.orb === "thinking" ? 1 + Math.sin(t * 6) * 0.04 : 1;

    this.rotY += ((idleY + curX) - this.rotY) * Math.min(1, dt * 7);
    this.rotX += ((idleX + curY) - this.rotX) * Math.min(1, dt * 7);

    this.pivot.rotation.y = this.rotY + this.spinAngle + (liveState.orb === "thinking" ? Math.sin(t * 2.2) * 0.35 : 0);
    this.pivot.rotation.x = this.rotX;
    this.pivot.position.y = Math.sin(t * 1.6) * 0.06;
    this.pivot.scale.setScalar((1 + this.hoverAmt * 0.07) * voicePulse);

    this.keyLight.position.x = Math.cos(t * 1.1) * 3.0;
    this.keyLight.position.y = 1.8 + Math.sin(t * 0.8) * 1.0;
    const theme = currentTheme();
    this.rimLight.color.setHex(theme === "jarvis" ? 0x00d8ff : 0xff2228);
    this.rimLight.intensity = 2.6 + this.hoverAmt * 2.2 + (liveState.orb !== "idle" ? 1.8 : 0);

    applyThemeMaterials(this.model, theme, this.hoverAmt, liveState.orb, liveState.level);
    this.renderer.render(this.scene, this.camera);
  }

  dispose() {
    this.disposed = true;
    LOGO_INSTANCES.delete(this);
    if (this.io) this.io.disconnect();
    if (this.renderer) { try { this.renderer.dispose(); } catch {} }
  }
}

function mountLogoSlots(root = document) {
  root.querySelectorAll(".jlogo3d-slot:not([data-logo3d-mounted])").forEach((slot) => {
    slot.dataset.logo3dMounted = "1";
    new LiveLogo3D(slot);
  });
}

// ═════════════════════════════════════════════════════════════════════════════
// PART B: Live Interactive 3D Icons (1 shared rAF, event delegation, 12-frame sprites)
// ═════════════════════════════════════════════════════════════════════════════
const SPRITE_FRAMES = 12;
const loadedSprites = new Set();

function spriteDirForTheme(theme) {
  if (theme === "ivory" || theme === "light") return "/static/icons3d-sprites-ivory/";
  if (theme === "jarvis") return "/static/icons3d-sprites-cyan/";
  return "/static/icons3d-sprites/";
}

function isSmallIcon(iconEl) {
  const img = iconEl.querySelector(":scope > img.jic3d");
  return !!img && Number(img.dataset.iconSize || 20) <= 28;
}

function ensureSpriteLayer(iconEl) {
  let sp = iconEl.querySelector(".jic-sprite");
  if (!sp) {
    sp = document.createElement("span");
    sp.className = "jic-sprite";
    sp.setAttribute("aria-hidden", "true");
    iconEl.appendChild(sp);
  }
  const name = iconEl.dataset.iconName;
  if (!name) return sp;
  const url = isSmallIcon(iconEl)
    ? (currentTheme() === "jarvis" ? "/static/icons3d-sprites-cyan/" : "/static/icons3d-sprites/") + name + "-glyph.webp"
    : spriteDirForTheme(currentTheme()) + name + ".webp";
  if (sp.dataset.src !== url) {
    sp.dataset.src = url;
    if (loadedSprites.has(url)) {
      sp.style.backgroundImage = 'url("' + url + '")';
      sp.dataset.ready = "1";
    } else {
      const pre = new Image();
      pre.onload = () => {
        loadedSprites.add(url);
        sp.style.backgroundImage = 'url("' + url + '")';
        sp.dataset.ready = "1";
      };
      pre.src = url;
    }
  }
  return sp;
}

function setSpriteFrame(iconEl, norm01) {
  const sp = ensureSpriteLayer(iconEl);
  if (sp && sp.dataset.ready === "1") {
    const idx = Math.max(0, Math.min(SPRITE_FRAMES - 1, Math.round(norm01 * (SPRITE_FRAMES - 1))));
    const pct = (idx / (SPRITE_FRAMES - 1)) * 100;
    sp.style.setProperty("--sp-pos", pct.toFixed(2) + "%");
    iconEl.classList.add("jic-sprite-on");
  }
}

const activeIcons = new Map();

function findIconInTarget(target) {
  if (!target || !target.closest) return null;
  const direct = target.closest(".jic-3d");
  if (direct) return direct;
  const btn = target.closest("button, a, .item, .tab, .att-chip");
  return btn ? btn.querySelector(".jic-3d") : null;
}

function activateIcon(el, playSweep = false) {
  if (!el || isReduced()) return;
  let st = activeIcons.get(el);
  if (!st) {
    st = { rect: el.getBoundingClientRect(), tx: 0, ty: 0, rx: 0, ry: 0, sx: 50, sy: 35, scrub: 0.5, autoPhase: 0, autoPlay: playSweep, leaving: false };
    activeIcons.set(el, st);
  } else {
    st.rect = el.getBoundingClientRect();
    st.leaving = false;
    if (playSweep) { st.autoPlay = true; st.autoPhase = 0; }
  }
  el.classList.add("jic-active");
  ensureSpriteLayer(el);
  kickLoop();
}

function deactivateIcon(el) {
  const st = activeIcons.get(el);
  if (!st) return;
  st.leaving = true;
  st.tx = 0; st.ty = 0;
  st.autoPlay = false;
  el.classList.remove("jic-press");
  kickLoop();
}

document.addEventListener("pointerover", (e) => {
  const icon = findIconInTarget(e.target);
  if (icon) activateIcon(icon, true);
}, { passive: true });

document.addEventListener("pointerout", (e) => {
  const icon = findIconInTarget(e.target);
  if (!icon) return;
  const next = findIconInTarget(e.relatedTarget);
  if (next !== icon) deactivateIcon(icon);
}, { passive: true });

document.addEventListener("pointermove", (e) => {
  const w = window.innerWidth || 1;
  const h = window.innerHeight || 1;
  liveState.pointerX = e.clientX / w;
  liveState.pointerY = e.clientY / h;
  liveState.mousePxX = e.clientX;
  liveState.mousePxY = e.clientY;

  if (isReduced()) return;
  const icon = findIconInTarget(e.target);
  if (icon) {
    let st = activeIcons.get(icon);
    if (!st) { activateIcon(icon, false); st = activeIcons.get(icon); }
    if (st && st.rect && st.rect.width > 0) {
      const host = icon.closest("button, a, .item, .tab") || icon;
      const r = host === icon ? st.rect : host.getBoundingClientRect();
      const nx = Math.max(0, Math.min(1, (e.clientX - r.left) / Math.max(1, r.width)));
      const ny = Math.max(0, Math.min(1, (e.clientY - r.top) / Math.max(1, r.height)));
      st.autoPlay = false;
      st.tx = (0.5 - ny) * 24;
      st.ty = (nx - 0.5) * 32;
      st.sx = nx * 100;
      st.sy = ny * 100;
      st.scrub = nx;
    }
  }
}, { passive: true });

document.addEventListener("pointerdown", (e) => {
  liveState.lastClickX = e.clientX;
  liveState.lastClickY = e.clientY;
  liveState.lastClickAt = performance.now();
  const icon = findIconInTarget(e.target);
  if (icon && !isReduced()) icon.classList.add("jic-press");
}, { passive: true });

document.addEventListener("pointerup", () => {
  activeIcons.forEach((_, el) => el.classList.remove("jic-press"));
}, { passive: true });

document.addEventListener("focusin", (e) => {
  if (e.target && e.target.matches && e.target.matches(":focus-visible")) {
    const icon = findIconInTarget(e.target);
    if (icon) activateIcon(icon, true);
  }
});

document.addEventListener("focusout", (e) => {
  const icon = findIconInTarget(e.target);
  if (icon) deactivateIcon(icon);
});

function stepIcons(dt) {
  for (const [el, st] of activeIcons) {
    if (!el.isConnected) { activeIcons.delete(el); continue; }
    if (st.autoPlay && !st.leaving) {
      st.autoPhase += dt * 3.8;
      const wave = Math.sin(st.autoPhase);
      st.tx = -6 * Math.cos(st.autoPhase * 0.7);
      st.ty = wave * 18;
      st.sx = 50 + wave * 34;
      st.sy = 34;
      st.scrub = 0.5 + wave * 0.45;
      if (st.autoPhase >= Math.PI * 2) st.autoPlay = false;
    }
    const k = Math.min(1, dt * 14);
    st.rx += (st.tx - st.rx) * k;
    st.ry += (st.ty - st.ry) * k;
    el.style.setProperty("--rx", st.rx.toFixed(2) + "deg");
    el.style.setProperty("--ry", st.ry.toFixed(2) + "deg");
    el.style.setProperty("--sx", st.sx.toFixed(1) + "%");
    el.style.setProperty("--sy", st.sy.toFixed(1) + "%");
    el.style.setProperty("--dx", (-st.ry * 0.16).toFixed(1) + "px");
    el.style.setProperty("--dy", (3 + st.rx * 0.14).toFixed(1) + "px");
    el.style.setProperty("--sc", st.leaving ? "1" : "1.1");

    if (!st.leaving) {
      setSpriteFrame(el, st.scrub);
    } else if (Math.abs(st.rx) < 0.25 && Math.abs(st.ry) < 0.25) {
      el.classList.remove("jic-active", "jic-sprite-on", "jic-press");
      el.style.removeProperty("--rx");
      el.style.removeProperty("--ry");
      el.style.removeProperty("--sc");
      activeIcons.delete(el);
    }
  }
}

// ═════════════════════════════════════════════════════════════════════════════
// PART C: JARVIS-ONLY Technical Nerves Canvas + Glazed 3D Panel Parallax
// ═════════════════════════════════════════════════════════════════════════════
const nerves = {
  canvas: null,
  ctx: null,
  w: 0,
  h: 0,
  nodes: [],
  edges: [],
  pulses: [],
  lastDrawMs: 0,
  staticDrawn: false,
};

function initNervesGraph(w, h) {
  nerves.w = w;
  nerves.h = h;
  const count = Math.max(26, Math.min(54, Math.floor((w * h) / 28000)));
  const nodes = [];
  let seed = 1337;
  const rand = () => { seed = (seed * 16807) % 2147483647; return (seed - 1) / 2147483646; };
  for (let i = 0; i < count; i++) {
    nodes.push({ x: rand() * w, y: rand() * h, vx: (rand() - 0.5) * 10, vy: (rand() - 0.5) * 10, r: 1.4 + rand() * 1.6 });
  }
  const edges = [];
  const maxDist = Math.min(260, Math.max(160, Math.hypot(w, h) * 0.16));
  for (let i = 0; i < nodes.length; i++) {
    let links = 0;
    for (let j = i + 1; j < nodes.length && links < 3; j++) {
      if (Math.hypot(nodes[i].x - nodes[j].x, nodes[i].y - nodes[j].y) < maxDist) {
        edges.push([i, j]);
        links++;
      }
    }
  }
  nerves.nodes = nodes;
  nerves.edges = edges;
  nerves.pulses = [];
  nerves.staticDrawn = false;
}

function ensureNervesCanvas() {
  if (!nerves.canvas) {
    let c = document.getElementById("jarvisNerves");
    if (!c) {
      c = document.createElement("canvas");
      c.id = "jarvisNerves";
      c.setAttribute("aria-hidden", "true");
      document.body.prepend(c);
    }
    nerves.canvas = c;
    nerves.ctx = c.getContext("2d");
  }
  const w = window.innerWidth || 1280;
  const h = window.innerHeight || 720;
  if (w !== nerves.w || h !== nerves.h || !nerves.nodes.length) {
    const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
    nerves.canvas.width = Math.floor(w * dpr);
    nerves.canvas.height = Math.floor(h * dpr);
    nerves.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    initNervesGraph(w, h);
  }
}

function drawJarvisNerves(now, dt) {
  if (currentTheme() !== "jarvis" || document.hidden) return;
  ensureNervesCanvas();
  const ctx = nerves.ctx;
  if (!ctx) return;

  const reduced = isReduced();
  if (reduced && nerves.staticDrawn) return;
  if (!reduced && now - nerves.lastDrawMs < 33) return;
  nerves.lastDrawMs = now;

  const { w, h, nodes, edges, pulses } = nerves;
  ctx.clearRect(0, 0, w, h);

  const thinking = liveState.orb === "thinking";
  const voiced = liveState.orb === "listening" || liveState.orb === "speaking";
  const speedMul = thinking ? 2.15 : voiced ? (1.35 + liveState.level * 1.4) : 1.0;

  if (!reduced) {
    for (const n of nodes) {
      n.x += n.vx * dt * speedMul;
      n.y += n.vy * dt * speedMul;
      if (n.x < 0 || n.x > w) n.vx *= -1;
      if (n.y < 0 || n.y > h) n.vy *= -1;
    }
  }

  ctx.lineWidth = 1;
  for (const [i, j] of edges) {
    const a = nodes[i], b = nodes[j];
    const d = Math.hypot(a.x - b.x, a.y - b.y);
    if (d > 300) continue;
    const alpha = (reduced ? 0.08 : 0.15) * (1 - d / 320);
    ctx.strokeStyle = "rgba(0, 216, 255," + alpha.toFixed(3) + ")";
    ctx.beginPath();
    ctx.moveTo(a.x, a.y);
    ctx.lineTo((a.x + b.x) * 0.5, a.y);
    ctx.lineTo(b.x, b.y);
    ctx.stroke();
  }

  // Nerve conduits from the Jarvis Orb to HUD readout panels
  const orbEl = document.getElementById("jarvisOrb");
  if (orbEl && orbEl.offsetWidth > 0) {
    const or = orbEl.getBoundingClientRect();
    const ox = or.left + or.width * 0.5;
    const oy = or.top + or.height * 0.5;
    const tSec = now * 0.001;
    document.querySelectorAll(".hud-panel").forEach((p, idx) => {
      const pr = p.getBoundingClientRect();
      if (pr.width <= 0) return;
      const px = pr.left < ox ? pr.right : pr.left;
      const py = pr.top + pr.height * 0.5;
      const midX = (ox + px) * 0.5;
      ctx.strokeStyle = "rgba(0, 224, 255," + (reduced ? "0.18" : "0.36") + ")";
      ctx.lineWidth = 1.35;
      ctx.beginPath();
      ctx.moveTo(ox, oy);
      ctx.lineTo(midX, oy + (idx === 0 ? -10 : 10));
      ctx.lineTo(px, py);
      ctx.stroke();

      if (!reduced) {
        const prog = (tSec * (0.65 * speedMul) + idx * 0.5) % 1;
        ctx.fillStyle = "rgba(150, 250, 255, 0.92)";
        ctx.beginPath();
        ctx.arc(ox + (px - ox) * prog, oy + (py - oy) * prog, 2.8 + (voiced ? liveState.level * 2.5 : 0), 0, Math.PI * 2);
        ctx.fill();
      }
    });
  }

  for (const n of nodes) {
    ctx.fillStyle = reduced ? "rgba(0, 216, 255, 0.22)" : "rgba(0, 228, 255, 0.44)";
    ctx.beginPath();
    ctx.arc(n.x, n.y, n.r, 0, Math.PI * 2);
    ctx.fill();
  }

  if (reduced) { nerves.staticDrawn = true; return; }

  const clickFresh = (now - liveState.lastClickAt) < 900;
  const attrX = clickFresh ? liveState.lastClickX : liveState.mousePxX;
  const attrY = clickFresh ? liveState.lastClickY : liveState.mousePxY;
  if (attrX > 0 && attrY > 0) {
    let drawn = 0;
    for (const n of nodes) {
      const d = Math.hypot(n.x - attrX, n.y - attrY);
      if (d < 190 && drawn < 5) {
        drawn++;
        ctx.strokeStyle = "rgba(100, 245, 255," + ((clickFresh ? 0.52 : 0.26) * (1 - d / 190)).toFixed(3) + ")";
        ctx.lineWidth = clickFresh ? 1.5 : 1.0;
        ctx.beginPath();
        ctx.moveTo(n.x, n.y);
        ctx.lineTo(attrX, attrY);
        ctx.stroke();
      }
    }
  }

  const maxPulses = thinking ? 24 : voiced ? 18 : 10;
  if (pulses.length < maxPulses && edges.length && Math.random() < (thinking ? 0.35 : 0.14)) {
    pulses.push({ eIdx: Math.floor(Math.random() * edges.length), t: 0, dir: Math.random() < 0.5 ? 1 : -1, spd: (0.45 + Math.random() * 0.65) * speedMul });
  }
  for (let i = pulses.length - 1; i >= 0; i--) {
    const p = pulses[i];
    p.t += dt * p.spd;
    if (p.t >= 1) { pulses.splice(i, 1); continue; }
    const [ai, bi] = edges[p.eIdx];
    const a = p.dir > 0 ? nodes[ai] : nodes[bi];
    const b = p.dir > 0 ? nodes[bi] : nodes[ai];
    ctx.fillStyle = "rgba(165, 252, 255, 0.9)";
    ctx.beginPath();
    ctx.arc(a.x + (b.x - a.x) * p.t, a.y + (b.y - a.y) * p.t, 2.2 + (voiced ? liveState.level * 2.2 : 0), 0, Math.PI * 2);
    ctx.fill();
  }

  const jpx = ((liveState.pointerX - 0.5) * 6.5).toFixed(2) + "deg";
  const jpy = ((0.5 - liveState.pointerY) * 5.0).toFixed(2) + "deg";
  document.querySelectorAll(".hud-panel").forEach((el) => {
    el.style.setProperty("--jpx", jpx);
    el.style.setProperty("--jpy", jpy);
  });
}

// ═════════════════════════════════════════════════════════════════════════════
// Single Shared rAF Loop
// ═════════════════════════════════════════════════════════════════════════════
let rafId = 0;
let lastFrameMs = performance.now();

function tick(now) {
  rafId = 0;
  const dt = Math.min(0.05, Math.max(0.004, (now - lastFrameMs) / 1000));
  lastFrameMs = now;

  if (!document.hidden) {
    if (activeIcons.size > 0) stepIcons(dt);
    for (const inst of LOGO_INSTANCES) inst.renderStaticOrLive(now, false);
    if (currentTheme() === "jarvis") drawJarvisNerves(now, dt);
  }

  const needLoop = !document.hidden && (
    activeIcons.size > 0 ||
    (!isReduced() && (LOGO_INSTANCES.size > 0 || currentTheme() === "jarvis"))
  );
  if (needLoop) rafId = requestAnimationFrame(tick);
}

function kickLoop() {
  if (!rafId && !document.hidden) {
    lastFrameMs = performance.now();
    rafId = requestAnimationFrame(tick);
  }
}

document.addEventListener("visibilitychange", () => { if (!document.hidden) kickLoop(); });
window.addEventListener("resize", () => {
  if (currentTheme() === "jarvis") { nerves.w = 0; nerves.staticDrawn = false; kickLoop(); }
}, { passive: true });

new MutationObserver(() => {
  nerves.staticDrawn = false;
  for (const inst of LOGO_INSTANCES) inst.renderStaticOrLive(performance.now(), true);
  if (currentTheme() === "jarvis") drawJarvisNerves(performance.now(), 0.016);
  kickLoop();
}).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme", "data-reduce-effects"] });

new MutationObserver((muts) => {
  for (const m of muts) {
    if (m.addedNodes && m.addedNodes.length) { mountLogoSlots(document); break; }
  }
}).observe(document.body, { childList: true, subtree: true });

window.JivLive3D = {
  mountLogoSlots,
  getLogoCount: () => LOGO_INSTANCES.size,
  isWebGLSupported: checkWebGL,
  setOrbState: (state, level = 0) => { liveState.orb = state || "idle"; liveState.level = level; kickLoop(); },
  isReduced,
};

mountLogoSlots(document);
kickLoop();
