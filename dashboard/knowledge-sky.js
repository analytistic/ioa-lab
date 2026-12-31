import { clusters, types } from "./knowledge-model.js?v=8";

const clamp = (x, low, high) => Math.min(high, Math.max(low, x));
const TAU = 2 * Math.PI;

// Fixed coordinates: adding a later publication never rearranges earlier ones.
function position(node) {
  const [, cx, cy, r, tone] = clusters[node.group];
  if (node.xy) {
    [node.x, node.y] = node.xy;
    node.tone = tone;
    node.size =
      node.kind === "concept"
        ? 7.4
        : node.group === "cross"
          ? 3.95
          : ["measure", "evidence"].includes(node.kind)
            ? 4.2
            : 3.1;
    return;
  }
  let seed = 2166136261;
  for (const c of node.key) seed = Math.imul(seed ^ c.charCodeAt(0), 16777619);
  const rnd = () =>
    ((seed = Math.imul(seed, 1664525) + 1013904223) >>> 0) / 4294967296;
  const phase = TAU * rnd();
  const radius =
    (0.13 + 0.84 * Math.sqrt(rnd())) * (node.kind === "reading" ? 0.75 : 1);
  const angle = phase + 0.34 * Math.sin(phase * 3 + radius * 5);
  const a = node.kind === "local" ? 1.06 : 1;
  node.x = cx + Math.cos(angle) * r * radius * a;
  node.y = cy + Math.sin(angle) * r * radius * a * 0.89;
  node.tone = tone;
  node.size =
    { reading: 2.25, material: 1.7, local: 1.32, policy: 4, documentation: 4 }[
      node.kind
    ] ||
    (node.group === "retail" ? 0.74 : node.group === "bulletin" ? 1.65 : 1.03);
}

export class Sky {
  constructor(canvas, tip, choose) {
    this.canvas = canvas;
    this.tip = tip;
    this.ctx = canvas.getContext("2d");
    this.choose = choose;
    this.scale = 1;
    this.offset = [0, 0];
    this.resize = new ResizeObserver(() => this.measure());
    this.resize.observe(canvas);
    new MutationObserver(() => this.measure()).observe(
      document.documentElement,
      { attributes: true, attributeFilter: ["data-theme"] },
    );
    canvas.addEventListener(
      "wheel",
      (e) => {
        e.preventDefault();
        this.zoom(Math.exp(-e.deltaY * 0.002), e.offsetX, e.offsetY);
      },
      { passive: false },
    );
    canvas.onpointerdown = (e) => {
      this.hideTip();
      this.drag = {
        x: e.offsetX,
        y: e.offsetY,
        origin: this.offset,
        moved: false,
      };
      canvas.setPointerCapture(e.pointerId);
    };
    canvas.onpointermove = (e) => {
      const x = e.offsetX,
        y = e.offsetY;
      if (this.drag) {
        const dx = x - this.drag.x,
          dy = y - this.drag.y;
        if (Math.hypot(dx, dy) > 3) this.drag.moved = true;
        if (this.drag.moved) {
          this.offset = [this.drag.origin[0] + dx, this.drag.origin[1] + dy];
          this.queue();
        }
        return;
      }
      const n = this.nearest(x, y, 9);
      if (!n) return this.hideTip();
      if (n !== this.hover) {
        this.hover = n;
        this.queue();
        tip.textContent = n.title + "  ·  " + (n.typeName || types[n.kind]);
        tip.hidden = false;
      }
      tip.style.left = clamp(x + 13, 6, this.w - tip.offsetWidth - 6) + "px";
      tip.style.top = Math.max(5, y - tip.offsetHeight - 13) + "px";
    };
    canvas.onpointerup = (e) => {
      if (this.drag && !this.drag.moved) {
        const n = this.nearest(
          e.offsetX,
          e.offsetY,
          e.pointerType === "mouse" ? 10 : 21,
        );
        if (n) choose(n);
      }
      this.drag = null;
    };
    canvas.onpointerleave = () => this.hideTip();
    canvas.onlostpointercapture = () => {
      this.drag = null;
    };
  }

  setGraph(graph) {
    this.graph = graph;
    this.focus = null;
    this.hideTip();
    if (graph) graph.nodes.forEach(position);
    this.fit();
    this.measure();
  }
  measure() {
    if (!this.graph || !this.canvas.clientWidth) return;
    const d = Math.min(2.5, window.devicePixelRatio || 1);
    this.w = this.canvas.clientWidth;
    this.h = this.canvas.clientHeight;
    this.canvas.width = Math.round(this.w * d);
    this.canvas.height = Math.round(this.h * d);
    this.ctx.setTransform(d, 0, 0, d, 0, 0);
    const css = getComputedStyle(this.canvas);
    this.colors = ["--kg-b", "--kg-r", "--kg-f", "--kg-x"].map((key) =>
      css.getPropertyValue(key).trim(),
    );
    this.ink = css.color;
    this.queue();
  }
  hideTip() {
    if (this.hover) this.queue();
    this.hover = null;
    this.tip.hidden = true;
  }
  fit() {
    this.scale = 1;
    this.offset = [0, 0];
    this.queue();
  }
  zoom(factor, x = this.w / 2, y = this.h / 2) {
    this.hideTip();
    const next = clamp(this.scale * factor, 0.75, 26),
      f = next / this.scale;
    this.offset = [x - this.w / 2, y - this.h / 2].map(
      (a, i) => a - (a - this.offset[i]) * f,
    );
    this.scale = next;
    this.queue();
  }
  highlight(node) {
    this.emphasis = node;
    this.queue();
  }
  select(n, reveal = false) {
    this.emphasis = null;
    this.focus = n;
    this.hideTip();
    if (reveal && n) {
      const peers = [...n.incoming, ...n.outgoing]
        .filter((e) => n.kind === "composed" || e.relation === "跨域合成")
        .map((e) => (e.child.node === n ? e.parent.node : e.child.node));
      if (peers.length) {
        const xs = [n.x, ...peers.map((p) => p.x)],
          ys = [n.y, ...peers.map((p) => p.y)];
        const l = Math.min(...xs),
          r = Math.max(...xs),
          u = Math.min(...ys),
          b = Math.max(...ys);
        this.scale = Math.min(8, 825 / (r - l), 515 / (b - u));
        this.offset = [
          (500 - (l + r) / 2) * this.sx(),
          (330 - (u + b) / 2) * this.sy(),
        ];
      } else {
        this.scale = Math.max(this.scale, 2.3);
        this.offset = [(500 - n.x) * this.sx(), (330 - n.y) * this.sy()];
      }
    }
    this.queue();
  }
  sx() {
    return ((this.w - 12) * this.scale) / 1000;
  }
  sy() {
    return ((this.h - 8) * this.scale) / 660;
  }
  nearest(x, y, r) {
    let best = r * r,
      hit;
    if (!this.graph) return;
    for (const n of this.graph.visible) {
      const dist = (n.X - x) ** 2 + (n.Y - y) ** 2;
      if (dist < best) {
        hit = n;
        best = dist;
      }
    }
    return hit;
  }
  queue() {
    if (this.frame) return;
    this.frame = requestAnimationFrame(() => {
      this.frame = null;
      this.draw();
    });
  }
  draw() {
    const { graph: g, ctx: c, w, h, scale: z, offset, colors } = this;
    if (!g || !w || !this.canvas.clientWidth) return;
    c.clearRect(0, 0, w, h);
    const sx = this.sx(),
      sy = this.sy(),
      x = (t) => w / 2 + (t - 500) * sx + offset[0],
      y = (t) => h / 2 + (t - 330) * sy + offset[1];
    const size = clamp(Math.sqrt((z * w) / 1500), 0.32, 2.8);
    const target = this.hover || this.focus;
    const neighbors = new Set();
    if (target && g.isComposed) {
      for (const e of [...target.incoming, ...target.outgoing]) {
        neighbors.add(e.parent.node);
        neighbors.add(e.child.node);
      }
    }
    const concepts = g.visible[0]?.kind === "concept";
    const linked = g.visible[0]?.kind === "evidence";
    const study = ["measure", "composed", "evidence"].includes(
      g.visible[0]?.kind,
    );
    for (const n of g.visible) {
      n.X = x(n.x);
      n.Y = y(n.y);
      n.inView = n.X >= -10 && n.X <= w + 10 && n.Y >= -10 && n.Y <= h + 10;
    }
    if (concepts) {
      for (const n of g.visible) {
        if (!n.inView) continue;
        const halo = c.createRadialGradient(
          n.X,
          n.Y,
          0,
          n.X,
          n.Y,
          25 * size + 8,
        );
        halo.addColorStop(0, colors[n.tone]);
        halo.addColorStop(1, "transparent");
        c.globalAlpha = 0.28;
        c.fillStyle = halo;
        c.fillRect(n.X - 90, n.Y - 90, 180, 180);
      }
    }
    for (const [key] of g.groups) {
      if (concepts || study) continue;
      const [, cx, cy, r, tone] = clusters[key];
      const glow = c.createRadialGradient(
        x(cx),
        y(cy),
        0,
        x(cx),
        y(cy),
        Math.max(0.1, r * sx * 1.25),
      );
      glow.addColorStop(0, colors[tone]);
      glow.addColorStop(1, "transparent");
      c.globalAlpha = 0.125;
      c.fillStyle = glow;
      c.fillRect(0, 0, w, h);
    }
    const line = (a, b) => {
      c.moveTo(a.X, a.Y);
      c.lineTo(b.X, b.Y);
    };
    for (let t = 0; t < 3; t++) {
      c.lineWidth = concepts ? 1 : 0.65;
      c.globalAlpha = concepts
        ? 0.48
        : linked
          ? 0.18
          : study
            ? 0.105
            : [0.042, 0.049, 0.098][t] * Math.min(1.6, size);
      c.strokeStyle = colors[t];
      c.beginPath();
      for (const {
        parent: { node: a },
        child: { node: b },
        relation,
      } of g.lines) {
        if (
          a.tone !== t ||
          (!a.inView && !b.inView) ||
          relation === "跨域合成" ||
          relation === "同期公开公告"
        )
          continue;
        line(a, b);
      }
      c.stroke();
    }
    if (g.groups.has("cross")) {
      c.globalAlpha = neighbors.size
        ? 0.045
        : Math.min(0.23, 0.08 + 0.08 * size);
      c.lineWidth = 0.85;
      c.strokeStyle = colors[3];
      c.beginPath();
      for (const e of g.lines)
        if (e.relation === "跨域合成") line(e.parent.node, e.child.node);
      c.stroke();
    }
    if (target) {
      c.globalAlpha = 0.86;
      c.strokeStyle = colors[target.tone];
      c.lineWidth = 1.05;
      for (const edge of [...target.incoming, ...target.outgoing]) {
        const peer =
          edge.parent.node === target ? edge.child.node : edge.parent.node;
        c.globalAlpha = this.emphasis && this.emphasis !== peer ? 0.12 : 0.92;
        if (edge.relation === "跨域合成") {
          c.strokeStyle = colors[edge.parent.node.tone];
          c.lineWidth = 1.65;
        } else {
          c.strokeStyle = colors[target.tone];
          c.lineWidth = 1.05;
        }
        c.setLineDash(
          edge.relation === "共用依据"
            ? [3, 3]
            : edge.relation === "同期公开公告"
              ? [2, 5]
              : [],
        );
        c.beginPath();
        const from = edge.parent.node,
          to = edge.child.node;
        line(from, to);
        c.stroke();
        if (
          edge.relation === "跨域合成" &&
          Math.hypot(to.X - from.X, to.Y - from.Y) > 28
        ) {
          c.save();
          c.translate((from.X + to.X) / 2, (from.Y + to.Y) / 2);
          c.rotate(Math.atan2(to.Y - from.Y, to.X - from.X));
          c.fillStyle = c.strokeStyle;
          c.beginPath();
          c.moveTo(4, 0);
          c.lineTo(-3, -3.5);
          c.lineTo(-3, 3.5);
          c.closePath();
          c.fill();
          c.restore();
        }
      }
      c.setLineDash([]);
    }
    for (const n of g.visible) {
      if (!n.inView) continue;
      const r = n.size * size;
      c.fillStyle = colors[n.tone];
      const mark = n.current || n.pending;
      const fresh = mark.day === g.day || n.pending?.day === g.day;
      if (fresh || n.size >= 4) {
        c.globalAlpha = 0.18;
        c.beginPath();
        c.arc(n.X, n.Y, r + 3, 0, TAU);
        c.fill();
      }
      c.globalAlpha =
        mark.kind === "withdraw"
          ? 0.24
          : fresh
            ? 1
            : n.kind === "material"
              ? 0.68
              : n.kind === "local"
                ? 0.5
                : n.size < 1
                  ? 0.62
                  : 0.88;
      if (neighbors.size && !neighbors.has(n)) c.globalAlpha *= 0.34;
      if (n.group === "cross") {
        c.beginPath();
        c.moveTo(n.X, n.Y - r * 1.22);
        c.lineTo(n.X + r * 1.12, n.Y);
        c.lineTo(n.X, n.Y + r * 1.22);
        c.lineTo(n.X - r * 1.12, n.Y);
        c.closePath();
        c.fill();
      } else if (["material", "measure", "evidence"].includes(n.kind))
        c.fillRect(n.X - r, n.Y - r, 2 * r, 2 * r);
      else {
        c.beginPath();
        c.arc(n.X, n.Y, Math.max(0.36, r), 0, TAU);
        if (!n.current) {
          c.strokeStyle = colors[n.tone];
          c.lineWidth = 1;
          c.stroke();
        } else c.fill();
      }
    }
    function ring(n, ink) {
      if (!n || !n.inView) return;
      const size0 = Math.max(n.size * size, 3);
      c.globalAlpha = 1;
      c.lineWidth = 1.55;
      c.strokeStyle = ink;
      c.beginPath();
      c.arc(n.X, n.Y, size0 + 4, 0, TAU);
      c.stroke();
      c.fillStyle = ink;
      c.beginPath();
      c.arc(n.X, n.Y, size0, 0, TAU);
      c.fill();
    }
    for (const n of neighbors) if (n !== target) ring(n, colors[n.tone]);
    ring(this.emphasis, this.ink);
    ring(this.focus, this.ink);
    ring(this.hover, this.ink);
  }
}
