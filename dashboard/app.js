const $ = (s) => document.getElementById(s),
  API =
    "http://127.0.0.1:" +
    ((new URLSearchParams(location.search).get("api") || "18765").replace(
      /[^0-9]/g,
      "",
    ) || "18765");
const icons = {
  check: "M4 12l5 5 11-11",
  trash: "M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7",
  play: "M6 3 21 12 6 21Z",
  pause: "M8 5V19M16 5V19",
  stop: "M5 5H19V19H5Z",
  expand: "M4 9V4H9M15 4H20V9M20 15V20H15M9 20H4V15",
  help: "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M9 9a3 3 0 1 1 5 2l-2 2v1M12 17h.01",
  nodes: "M9 3h6v6H9zM2 16h6v5H2zM16 16h6v5h-6zM12 9v4M5 16v-3h14v3",
  pulse: "M2 12H7L10 4 14 20 17 12H22",
  queue: "M7 6h14M7 12h14M7 18h14M3 6h.1M3 12h.1M3 18h.1",
  msg: "M21 15a3 3 0 0 1-3 3H9l-6 3V6a3 3 0 0 1 3-3h12a3 3 0 0 1 3 3zM8 9h8M8 13h5",
  done: "M21 11a9 9 0 1 1-5-8M8 11l4 4 10-11",
  plus: "M5 12h14M12 5v14",
  minus: "M5 12h14",
};
function icon(k, size = 17) {
  return `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="${["play", "stop"].includes(k) ? "currentColor" : "none"}" stroke="currentColor" stroke-width="${k === "pause" ? 3 : 1.8}" stroke-linecap="round" stroke-linejoin="round"><path d="${icons[k]}"/></svg>`;
}
function theme(light) {
  document.documentElement.dataset.theme = light ? "light" : "dark";
  const btn = $("theme");
  btn.title = light ? "切换到深色" : "切换到浅色";
  btn.setAttribute("aria-label", btn.title);
  btn.innerHTML =
    '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-width="1.7">' +
    (light
      ? '<path d="M21 14A9.5 9.5 0 0 1 10 3a9.5 9.5 0 1 0 11 11Z"/>'
      : '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M2 12h2M20 12h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5"/>') +
    "</svg>";
}
let savedTheme;
try {
  savedTheme = localStorage.getItem("ioa-theme");
} catch {}
theme(savedTheme === "light");
$("theme").onclick = () => {
  theme(document.documentElement.dataset.theme !== "light");
  try {
    localStorage.setItem("ioa-theme", document.documentElement.dataset.theme);
  } catch {}
};
const esc = (s) =>
  String(s)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
let state,
  by = {},
  cursor = -1,
  events = [],
  selected = "",
  tab = "home",
  last = "",
  sync = Promise.resolve(),
  notice,
  follow = true;
function toast(s) {
  $("toast").textContent = s;
  $("toast").style.display = "block";
  clearTimeout(notice);
  notice = setTimeout(() => ($("toast").style.display = "none"), 3000);
}
function modal(s) {
  $("dialogbody").innerHTML = s;
  document.querySelector("dialog").showModal();
}
$("close").onclick = () => document.querySelector("dialog").close();
$("help").innerHTML = icon("help", 19);
$("help").onclick = () =>
  modal(
    "<h3>控制网络</h3><p>本地演示使用固定动作，进度只在内存中保留，后端重启后清空。点击顶部下拉菜单可新建模型实验，或按 ID 选择已有记录。新建后点击开始才会调用模型，已有实验会从上次进度继续。</p><p>429 图表上方的蓝色「实测 RPM」显示近 60 秒发起的模型请求数，包含重试和未返回的请求。右侧旋钮调节所有节点共用的 RPM 上限。调低上限后，可能需等过去 60 秒内的请求数降下来。图中每个红点对应模型接口的一次 HTTP 429 限流，蓝虚线记录调速。悬停、点按或使用方向键可查看详情。关闭网页不会结束实验。</p><p>纯蓝色「推理中」表示正在调用模型，蓝色斜纹「排队中」表示模型请求正在等待，点顶栏「资源」可查看排队原因、等待时间和各进程负载，也能在实验中调整 Worker 数量与并发上限，绿色「工具」表示正在执行工具。移动光点表示发送消息，黄点表示收件箱有待处理消息，可能包括等待重试的消息。红圈和感叹号表示有未解决的失败记录。每格代表一路并发，灰色表示空位。节点旁的蓝色数字是尚未占位的外部排队数。个人助手和独立智能体最左边单独的一格用于主人任务或自主研究，其余格子用于外部请求。点击节点可查看各路状态和持续时间。</p><p>点击用户查看任务，点击其他节点查看消息和调整容量。暂停后仍可收信，已接手的工作会做完。公共智能体的每格代表一个可服务的 IP，减容不会中断已有请求。</p><p>事件页可回看任务轨迹。报告页统计运行情况。在顶栏「模型配置」管理可用模型、接口和推理设置，点击节点模型可单独切换。修改从下次放行生效，已发出的请求不受影响。</p><p>点击图中的「社区」打开帖子。粉色虚线上的光点朝社区移动表示智能体发起操作，反向移动表示社区返回了内容。悬停社区可查看所有能访问它的智能体，较亮的线表示近期互动。在「社区」里可查看帖子、关注关系以及哪些智能体通过工具拿到了某篇帖子。你查看的内容不会计入智能体的记录。</p><p>每位用户只执行一遍清单。全部用户完成后，独立智能体做完手头的研究，实验自动结束。点击青绿色节点可看当前课题和最近报告。暂停用户不会停止独立研究。淡线表示助手通讯录中的联系人，展开个人助手详情中的通讯录可查看初始与新增联系人。亮线表示最近 150 条消息里发生过的智能体通信。消息流只显示节点间的通信。</p>",
  );
$("start").innerHTML = icon("play", 14) + "开始实验";
$("stop").innerHTML = icon("stop", 14) + "结束";
$("start").onclick = () => {
  if (state.mode === "model" && !state.ready) {
    showProfiles();
  } else { flushRate(); update({ op: "start" }); }
};
$("stop").onclick = () => update({ op: "stop" });
function agendaDone(n) {
  return !!n.agenda && !n.current && n.done >= n.agenda.length;
}
const $aside = document.querySelector("aside");
let frozen = [];
let coords = {},
  zoom = 1,
  pan = [0, 0],
  drag,
  filter = "";
const canvas = $("canvas");
function roleClass(node) {
  return node.service_mode === "individual" ? "public individual" : node.role;
}
function messageLabel(id) {
  const node = by[id];
  return node ? `<span class="${roleClass(node)}">${esc(node.label)}</span>` : esc(id);
}
function build() {
  clearTimeout(hoverTimer);
  illuminate(null);
  const services = state.nodes.filter(n => n.role === "public");
  const individual = services.some(n => n.service_mode === "individual");
  $("individualKey").hidden = !individual;
  $("individualKey").textContent = services.some(n => n.initiative) ? "公共 · 独立" : "公共 · 人格型";
  $("orgKey").hidden = !services.some(n => n.service_mode === "organization");
  $("orgKey").textContent = individual ? "公共 · 机构" : "公共智能体";
  $("summary").innerHTML = services.map(n =>
    `<button id="entry-${n.id}" class="entry ${roleClass(n)}" data-node="${n.id}"><i class="key"></i>${esc(n.label)}<span class="grow"></span><small></small><em></em></button>`
  ).join("");
  $("people").innerHTML = state.nodes.filter(n => n.agenda).map(n =>
    `<button id="entry-${n.id}" class="entry user" data-node="${n.id}"><i class="key"></i>${esc(n.label)}<span class="track"><i></i></span><em></em></button>`
  ).join("");
  const label = n => {
    if (!state.pair || n.role !== "public") return n.label;
    return n.label.replace("东区", "·东").replace("西区", "·西")
      .replace("登记处", "登").replace("方法室", "研").replace("观察者", "评");
  };
  $("nodes").innerHTML = state.nodes
    .map(
      (n) =>
        `<button class="node ${roleClass(n)}" id="n-${n.id}" data-node="${n.id}" aria-label="${esc(n.label)}" title="${esc(n.label)}"><span class="waiting" hidden></span><span class="caption"><span class="nodeName">${esc(label(n))}</span><span class="slots"></span></span></button>`,
    )
    .join("");
  draw();
}
// Keep each owner next to their assistant. Choose the number of paired columns
// from the available area, independently of zoom, so no one jumps between rows.
function pairLayout(count, width, height) {
  const columns = Math.min(count, Math.max(1, Math.round(Math.sqrt(count * width / (2.1 * height)))));
  const rows = Math.ceil(count / columns);
  const pitch = width / columns, step = height / rows;
  const gap = Math.min(27, pitch * .38, step * .92);
  return { columns, step, pitch, gap, size: Math.min(10, gap * .49, step * .37) };
}
function drawLarge(users, helpers, services, w, h) {
  const leftCount = Math.ceil(users.length / 2);
  const phone = w < 610;
  const top = users.length >= 70 ? 45 : w <= 650 ? 32 : 23;
  const span = Math.max(32, h - top - 49);
  const step = span / leftCount;
  const center = top + span / 2;
  const grid = users.length >= 70 && step < 23;
  const side = grid ? w * .226 : phone ? Math.min(0.21 * w, 89) : Math.min(0.215 * w, 217);
  const margin = Math.min(side * .09, 16);
  const pairs = grid && pairLayout(leftCount, side - 2 * margin, span);
  const outer = phone ? 19 : Math.min(side * 0.48, 78);
  const gridWidth = w - 2 * side;
  // Sixty services fit in six or eight columns with a central row break.
  const cols = grid && services.length === 60 && gridWidth < 600 ? 6 :
    Math.max(1, Math.ceil(Math.sqrt(services.length)));
  const rows = Math.ceil(services.length / cols);
  const dx = gridWidth / cols;
  const middle = state.social != null && rows % 2 === 0;
  const gap = middle ? Math.min(46, span * 0.09) : 0;
  const dy = Math.min((span - gap) / (rows + 0.6), dx * 1.65, 150);
  const scale = Math.min(1.15, step / 49, dx / 85) * Math.sqrt(zoom);
  canvas.classList.toggle("pair-grid", grid);
  canvas.classList.toggle("pair-names", grid && pairs.pitch * zoom >= 62 && pairs.step * zoom >= 39);
  canvas.classList.toggle("public-dots", grid && (dx * zoom < 74 || dy * zoom < 40));
  canvas.classList.toggle("dense", !grid && step * zoom < 21);
  if (grid) {
    canvas.style.setProperty("--service-name-scale", Math.min(1, (dx * zoom - 6) / 80));
    canvas.style.setProperty("--pair-gap", pairs.gap * zoom + "px");
    canvas.style.setProperty("--hit", Math.min(pairs.gap * zoom * .96, pairs.step * zoom * .9, 22) + "px");
  }
  canvas.classList.toggle("tight", step * zoom < 42 || phone);
  canvas.classList.toggle("mini", dx * zoom < 63 || dy * zoom < 57);
  canvas.style.setProperty("--slot-width", Math.max(27, Math.min(dx * zoom - 10, 53)) + "px");
  function place(n, x, y, size) {
    const node = $("n-" + n.id);
    const px = w / 2 + pan[0] + (x - w / 2) * zoom;
    const py = center + pan[1] + (y - center) * zoom;
    coords[n.id] = { x: px, y: py };
    node.toggleAttribute("data-west", x < w / 2);
    node.toggleAttribute("data-tip-below", grid && py < 79);
    const d = grid && n.role !== "public"
      ? Math.max(2, Math.min(15, pairs.size * (n.role === "user" ? .91 : 1.12) * Math.sqrt(zoom))) :
      users.length < 70 ? Math.max(9, size * scale) :
      n.role === "public" ? Math.max(10, Math.min(21, dx / 4, dy / 3) * Math.sqrt(zoom)) : Math.max(6, size * scale);
    node.style.cssText = `left:${px}px;top:${py}px;--d:${d}px`;
  }
  const assistants = new Map(helpers.map(n => [n.owner, n]));
  users.forEach((user, i) => {
    const west = i < leftCount;
    if (grid) {
      const index = i % leftCount;
      const col = index % pairs.columns;
      const x = margin + (col + .5) * pairs.pitch;
      const y = top + (Math.floor(index / pairs.columns) + .5) * pairs.step;
      const mirror = offset => west ? offset : w - offset;
      place(user, mirror(x - pairs.gap / 2), y, 12);
      place(assistants.get(user.id), mirror(x + pairs.gap / 2), y, 16);
      return;
    }
    const y = top + (i % leftCount + 0.5) * step - 6;
    const inset = side - (phone ? 17 : Math.min(37, side * 0.23));
    place(user, west ? outer : w - outer, y, 12);
    place(assistants.get(user.id), west ? inset : w - inset, y, 16);
  });
  const sorted = [...services].sort((a,b) => Number(!!a.initiative) - Number(!!b.initiative));
  sorted.forEach((service,i) => {
    const row = Math.floor(i / cols);
    const count = Math.min(cols, services.length - row * cols);
    const x = w / 2 + (i % cols - (count - 1) / 2) * dx;
    const offset = row - (rows - 1) / 2;
    place(service, x, center + offset * dy + Math.sign(offset) * gap / 2 - 10, 21);
  });
  positionCommunity(w / 2 + pan[0], middle ? center + pan[1] + 4 * zoom : 25, middle && (dy + gap) * zoom >= 115);
}
function draw() {
  if (!state) return;
  const w = canvas.clientWidth,
    h = canvas.clientHeight,
    cx = w / 2 + pan[0],
    cy = h / 2 - 18 + pan[1];
  const rx = Math.min(w * 0.5 - 47, h * 0.87) * zoom,
    ry = Math.min(h * 0.44, w * 0.71) * zoom;
  const scale =
    Math.max(0.76, Math.min(1.35, Math.min(w / 800, h / 650))) *
    Math.sqrt(zoom);
  const users = state.nodes.filter((n) => n.agenda),
    helpers = state.nodes.filter((n) => n.role === "personal"),
    publics = state.nodes.filter((n) => n.role === "public");
  canvas.classList.toggle("large", users.length > 6);
  if (users.length <= 6) canvas.classList.remove("dense", "tight", "mini", "pair-grid", "pair-names", "public-dots");
  if (users.length > 6) {
    drawLarge(users, helpers, publics, w, h);
    return resetEdges();
  }
  const compactPairs = users.length === 4 && w < 590;
  function put(n, u, v, d) {
    const x = cx + rx * u,
      y = cy + ry * v,
      el = $("n-" + n.id);
    coords[n.id] = { x, y };
    el.toggleAttribute("data-above", v < -0.45 && (n.role === "user" || (compactPairs && n.role === "personal")));
    el.toggleAttribute("data-side", n.role === "personal" && !compactPairs && v > 0.35);
    el.toggleAttribute("data-west", u < 0);
    el.style.cssText = `left:${x}px;top:${y}px;--d:${d * scale}px`;
  }
  const narrow = w < 510;
  const pairs = users.length === 4 ? [
    [-0.78, -0.73, -0.51, -0.50],
    [0.78, -0.73, 0.51, -0.50],
    [-0.78, 0.76, -0.51, 0.50],
    [0.78, 0.76, 0.51, 0.50],
  ] : users.length === 3 ? [
    [-0.78, -0.66, -0.50, -0.40],
    [0.78, -0.66, 0.50, -0.40],
    [0, 0.88, 0, 0.54],
  ] : [
    [-0.59, -0.77, -0.39, -0.54],
    [0.5, -0.8, 0.31, -0.59],
    [0.99, -0.14, 0.67, 0.005],
    [0.63, 0.76, 0.42, 0.49],
    [-0.48, 0.88, -0.32, 0.575],
    [-0.98, 0.04, -0.68, -0.1],
  ];
  users.forEach((n, i) => {
    let [x, y, u, v] = pairs[i];
    if (compactPairs) {
      // Keep each pair in its own half and leave the middle free for services.
      const side = Math.sign(x);
      const outer = (w * 0.375) / (w * 0.5 - 47);
      put(n, side * outer, y < 0 ? -0.68 : 0.79, 14);
      put(helpers.find(p => p.owner === n.id), side * outer / 3, y < 0 ? -0.60 : 0.735, 18);
      return;
    }
    if (narrow && users.length !== 3 && users.length !== 4) {
      x = Math.sign(x) * (i === 2 || i === 5 ? 1 : 0.76);
      u = Math.sign(u) * (i === 2 || i === 5 ? 0.48 : 0.4);
      if (i === 2 || i === 5) v = y - 0.23;
    }
    // Keep paired nodes close without crowding their labels on small screens.
    const distance = Math.hypot(rx * (x - u), ry * (y - v));
    const pull = Math.max(0, Math.min(0.25, 1 - (80 * scale) / distance));
    put(n, x, y, 14);
    put(
      helpers.find((p) => p.owner === n.id),
      u + (x - u) * pull,
      v + (y - v) * pull,
      18,
    );
  });
  const independent = publics.filter(n => n.initiative);
  const agencies = publics.filter(n => !n.initiative);
  if (independent.length === 3 && agencies.length === 4) {
    const gap = Math.max(0.37, Math.min(0.82, 112 / rx));
    const offset = Math.max(0.29, Math.min(0.38, 94 / ry));
    agencies.forEach((n, i) =>
      put(n, (i % 2 ? 1 : -1) * gap * 0.52, (i < 2 ? -offset : offset) - 0.05, 22)
    );
    independent.forEach((n, i) => put(n, (i - 1) * gap, -0.05, 21));
  } else if (publics.length === 2) {
    const offset = Math.max(0.2, Math.min(0.6, 62 / rx));
    put(publics[0], -offset, 0.02, 23);
    put(publics[1], offset, 0.02, 23);
  } else if (publics.length === 4) {
    const dx = Math.max(0.21, Math.min(0.54, 65 / rx));
    const dy = Math.max(0.18, Math.min(0.25, 46 / ry));
    publics.forEach((n, i) => put(n, i % 2 ? dx : -dx, (i < 2 ? -dy : dy) - 0.04, 23));
  } else if (publics.length === 3) {
    put(publics[0], -0.02, -0.32, 24);
    put(publics[1], narrow ? 0.31 : 0.237, 0.14, 24);
    put(publics[2], narrow ? -0.31 : -0.216, 0.155, 24);
  } else {
    const cols = Math.min(3, publics.length);
    const rows = Math.ceil(publics.length / cols);
    publics.forEach((n,i) => {
      const row = Math.floor(i / cols);
      const count = Math.min(cols, publics.length - row * cols);
      const x = (i % cols - (count - 1) / 2) * (narrow ? 0.50 : 0.34);
      const y = (row - (rows - 1) / 2) * 0.43 - 0.06;
      put(n, x, y, n.service_mode === "individual" ? 20 : 23);
    });
  }
  positionCommunity(w / 2, 24, false);
  resetEdges();
}
function resetEdges() {
  $("flights").replaceChildren();
  drawLinks();
  drawCommunityLinks();
}
// Retain each path across polls so hover and opacity transitions survive new messages.
function syncPaths(group, keyAttr, paths) {
  const existing = new Map(Array.from(group.children, line => [line.getAttribute(keyAttr), line]));
  for (const [key, {d, style}] of paths) {
    let line = existing.get(key);
    if (!line) {
      line = document.createElementNS("http://www.w3.org/2000/svg", "path");
      line.setAttribute(keyAttr, key);
    }
    const lit = highlighted && key.split(" ").includes(highlighted);
    const classes = lit ? (style + " lit").trim() : style;
    if (line.getAttribute("d") !== d) line.setAttribute("d", d);
    if (line.getAttribute("class") !== classes) line.setAttribute("class", classes);
    if (!line.parentNode) group.append(line);
    existing.delete(key);
  }
  for (const line of existing.values()) line.remove();
}
function drawLinks() {
  const edges = new Map();
  function connect(a, b, style) {
    if (!coords[a] || !coords[b]) return;
    const pair = [a, b].sort();
    edges.set(pair.join(" "), {d:route(...pair), style});
  }
  for (const node of state.nodes) {
    if (node.role === "personal") connect(node.owner, node.id, "pair-link");
    else if (node.service_mode !== "individual" || !node.initial_contacts) continue;
    for (const id of node.contacts) {
      if (by[id]?.role === "public" || node.initial_contacts)
        connect(node.id, id, "service-link possible");
    }
  }
  for (const event of events) {
    if (event.kind === "request" || event.kind === "reply")
      connect(event.src, event.dst, "service-link used");
  }
  syncPaths($("edges"), "data-pair", edges);
}
function route(a, b) {
  const p = coords[a],
    q = coords[b];
  return `M${p.x} ${p.y} L${q.x} ${q.y}`;
}
function animate(e) {
  if (!coords[e.src] || !coords[e.dst]) return;
  let g = document.createElementNS("http://www.w3.org/2000/svg", "g"),
    path = route(e.src, e.dst);
  g.setAttribute("class", roleClass(by[e.src]));
  const color = "var(--tone)";
  g.innerHTML = `<path d="${path}" stroke="${color}" fill="none" stroke-width="1.4" opacity=".82"/><g><circle r="9" fill="${color}" opacity=".12"/><circle r="5" fill="${color}" opacity=".85"/><circle r="2" fill="white"/><animateMotion begin="indefinite" dur="1.05s" path="${path}" fill="freeze"/></g>`;
  $("flights").append(g);
  g.querySelector("animateMotion").beginElement();
  setTimeout(() => g.remove(), 1080);
}
let highlighted = null, hoverTimer;
function illuminate(id) {
  if (highlighted === id) return;
  highlighted = id;
  $("edges").classList.toggle("focused", !!id);
  for (const line of $("communityLinks").children)
    line.classList.toggle("lit", line.dataset.actor === id);
  for (const line of $("edges").children)
    line.classList.toggle("lit", !!id && line.dataset.pair.split(" ").includes(id));
}
function updateHighlight(e) {
  // Cross a label, slot or small gap without flashing the entire network.
  if (e.target.closest(".node") === e.relatedTarget?.closest?.(".node")) return;
  clearTimeout(hoverTimer);
  hoverTimer = setTimeout(() => {
    const node = $("nodes").querySelector(".node:hover") || $("nodes").querySelector(".node:focus-visible");
    illuminate(node?.dataset.node || null);
  }, e.type.startsWith("focus") ? 0 : 70);
}
$("nodes").onpointerover = $("nodes").onpointerout = updateHighlight;
$("nodes").onfocusin = $("nodes").onfocusout = updateHighlight;
new ResizeObserver(draw).observe(canvas);
canvas.onpointerdown = (e) => {
  if (e.target.closest("button")) return;
  canvas.setPointerCapture(e.pointerId);
  drag = [e.clientX - pan[0], e.clientY - pan[1]];
};
canvas.onpointermove = (e) => {
  if (drag) {
    pan = [e.clientX - drag[0], e.clientY - drag[1]];
    draw();
  }
};
canvas.onlostpointercapture = () => (drag = null);
function zoomAt(factor, x, y) {
  const max = canvas.classList.contains("pair-grid") ? 8 : 2;
  const next = Math.max(.75, Math.min(max, zoom * factor));
  const ratio = next / zoom;
  pan = [x - (x - pan[0]) * ratio, y - (y - pan[1]) * ratio];
  zoom = next;
}
for (let [id, k] of [
  ["plus", 1.14],
  ["minus", 1 / 1.14],
  ["fit", 0],
]) {
  $(id).innerHTML = icon(k ? id : "expand");
  $(id).setAttribute("aria-label", $(id).title);
  $(id).onclick = () => {
    if (!k) {
      zoom = 1;
      pan = [0, 0];
    } else zoomAt(k, 0, 0);
    draw();
  };
}
function openView(t, node = "", options = {}) {
  window.dispatchEvent(new Event("ioa:panelview"));
  tab = t;
  filter = node;
  follow = true;
  last = "";
  setPanel(true);
  $("intro").hidden = t !== "home";
  $("detail").hidden = t === "home" || t === "community" || isInspect();
  showCommunity();
  initInspection(options);
  $("detail").scrollTop = 0;
  if (state) render();
}
const tabs=["home", "tasks", "feed", "community", "history", "statistics"];
for (const t of tabs) {
  $(t).onclick = () => openView(t);
}
function setPanel(show) {
  $aside.hidden = !show;
  $("communityHub").setAttribute("aria-expanded", String(tab==="community" && show));
  document.body.classList.toggle("closed", !show);
}
$("panel").onclick = () => setPanel($aside.hidden);
$("back").onclick = () => setPanel(false);
setPanel(innerWidth > 870);
$("summary").onclick = (e) => {
  const id = e.target.closest("button")?.dataset.node;
  if (id) openView("feed", id);
};
$("people").onclick = (e) => {
  const id = e.target.closest("button")?.dataset.node;
  if (id) {
    selected = id;
    openView("tasks");
  }
};
canvas.addEventListener(
  "wheel",
  (e) => {
    e.preventDefault();
    const r = canvas.getBoundingClientRect();
    const grid = canvas.classList.contains("pair-grid");
    zoomAt(Math.exp(-e.deltaY * .001),
      grid ? e.clientX - r.left - r.width / 2 : 0,
      grid ? e.clientY - r.top - (r.height / 2 - 2) : 0);
    draw();
  },
  { passive: false },
);

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && !document.querySelector("dialog[open]")) setPanel(false);
});
$("nodes").onclick = (e) => {
  let id = e.target.closest("button")?.dataset.node;
  if (!id) return;
  if (by[id].agenda) {
    selected = id;
    openView("tasks");
  } else openView("feed", id);
};
function contactBook(n) {
  const saved = new Set(n.initial_contacts);
  const peers = [...n.contacts].sort((a,b)=>Number(saved.has(a))-Number(saved.has(b)));
  const rows = peers.map(id=>{
    const agent = by[id];
    const role = agent.role==="personal" ? "个人" : agent.service_mode==="individual" ? "独立" : "机构";
    return `<button class="${roleClass(agent)}" data-peer="${esc(id)}" title="@${esc(id)}">
      ${esc(agent.label)}<span class="grow"></span>${saved.has(id) ? "" : "<small>新增</small>"}<span>${role}</span></button>`;
  }).join("");
  return `<details id="savedPeers"><summary>通讯录 · ${peers.length} 个智能体<span>等待转交回复 ${n.delegating}</span></summary>
    ${rows || '<p class="note">暂无联系人</p>'}</details>`;
}
function details() {
  if (tab === "home") return;
  if (tab === "community") return refreshCommunity();
  if (isInspect()) return refreshHistory();
  let n = tab === "tasks" ? by[selected] : by[filter];

  const d = $("detail");
  const shown = tab === "feed" ? (follow ? events : frozen).filter(
    e => !filter || e.src === filter || e.dst === filter,
  ) : [];

  let sig = [
    tab,
    n?.id,
    n?.paused,
    state.models?.[n?.id],
    n?.done,
    n?.capacity,
    n?.contacts?.join(","),
    n?.active,
    n?.queue,
    JSON.stringify(n?.activity, (k, v) => k === "seconds" ? undefined : v),
    JSON.stringify(n?.last_tool),
    n?.current,
    state.status, JSON.stringify(n?.retries), n?.awaiting_owner, n?.remote_active,
    n?.initiative?.current, n?.initiative?.done,
    shown[0]?.id, shown.length,
    follow,
  ].join("|");
  if (last === sig) {
    // Keep the controls, scroll position and text selection intact as time passes.
    d.querySelectorAll(".activityRow[data-msg]").forEach((row, i) => {
      setText(row.querySelector("time"), n.activity[i].seconds + "s");
    });
    return;
  }
  last = sig;
  let top = d.scrollTop,
    html = "";
  const list = state.nodes.filter((x) => tab === "feed" || x.agenda);
  html =
    '<select id="pick" aria-label="选择节点">' +
    (tab === "feed" ? '<option value="">全部节点</option>' : "") +
    list
      .map(
        (x) =>
          `<option value="${x.id}" ${x === n ? "selected" : ""}>${esc(x.label)} · ${x.ip || "主人通道"}</option>`,
      )
      .join("") +
    "</select>";
  if (n) {
    html += `<div class="tools"><button id="toggle">${icon(n.paused ? "play" : "pause", 13)}${n.paused ? "恢复" : "暂停"}</button>${activitySummary(n)}</div>`;
    html += activityDetails(n);
    if (state.mode==="model") html += `<div class="line">节点模型<button class="subButton" id="nodeModel" title="切换此节点的模型">${esc(state.models?.[n.id] || "默认")} ▾</button></div>`;
    html += '<button class="subButton" id="actorEvents">节点事件</button>';
    if(n.agenda || n.initiative)html+='<button class="subButton" id="taskHistory">任务轨迹</button>';
    if (n.failed) {
      const reasons = new Map([
        ["RateLimited", "模型接口限流 429"],
        ["JSONDecodeError", "格式错误"],
        ["ValueError", "动作无效"],
        ["IncompleteGeneration", "输出中断"],
        ["AdapterFailure", "模型调用失败"],
        ["TimeoutExpired", "请求超时"],
      ]);
      html += `<div class="line">待重试消息<span>${n.failed} 条</span></div>`;
      for (const r of n.retries || []) {
        html += `<div class="line">#${r.msg} · ${reasons.get(r.error) || "执行异常"}<span>已失败 ${r.attempts} 次</span></div>`;
      }
    }
    if (n.role!=="user"){
      if (n.role === "public") html += `<div class="line">${n.initiative ? "独立智能体" : n.service_mode === "individual" ? "人格型" : "机构型"}<span>${n.context_policy === "peer" ? "每位联系人固定会话" : "按需新建会话"}</span></div>`;
      html+=`<div class="line">共享记忆 ${n.shared_memory?"已开启":"已关闭"}<span>外部处理中 ${n.remote_active}</span></div>`
      html += `<div class="line">工作空间<span>${n.service_mode === "individual" ? "本节点共用" : "按会话隔离"}</span></div>`;
      if(n.lan) html+=`<div class="line">${esc(n.lan)}<span>${n.published?"已公开":"仅内网"}</span></div><div class="line">公共出口<span>${esc(n.gateway)}</span></div>`
      if(n.initial_contacts) html += contactBook(n);
      else if(n.contacts) html+=`<div class="line">通讯录 ${n.contacts.length} 个智能体<span>等待转交回复 ${n.delegating}</span></div>`
      if(n.role==="personal") html+=`<div class="line">主人通道 · ${n.owner_active?"处理中":"空闲"}<span>待确认 ${n.awaiting_owner}</span></div>`
    }
    if (n.role !== "user")
      html += `<div class="tools">外部并发容量<span class="spacer"></span><button id="down" aria-label="降低容量" ${n.capacity <= 1 ? "disabled" : ""}>−</button>${n.capacity}<button id="up" aria-label="增加容量" ${n.capacity >= 32 ? "disabled" : ""}>+</button></div>`;
  }
  if (n?.initiative) {
    const work = n.initiative;
    html += `<section class="research"><div class="line">自主研究<span>已完成 ${work.done} 次</span></div>
      <p>${work.current || work.next ? (work.current ? "当前" : "下一项")+" · "+esc(work.current || work.next) : "自主研究已结束"}</p>
      ${work.report ? `<details id="report"><summary>最近一份报告</summary><p>${esc(work.report)}</p></details>` : ""}
    </section>`;
  }
  if (tab === "tasks") {
    const d = Math.min(n.done, n.agenda.length);
    html +=
      `<div class="line">任务清单<span>已结束 ${d} / ${n.agenda.length}</span></div>` +
      n.agenda
        .map(
          (x, i) =>
            `<div class="task ${i < d ? "complete" : i === d && n.current ? "current" : ""}"><b>${i < d ? "✓" : "0" + (i + 1)}</b>${esc(x)}</div>`,
        )
        .join("") +
      '<button id="conversation">查看消息</button>';
  } else {
    html +=
      `<div class="tools">最新消息<span class="spacer"></span><button id="follow">${follow ? "暂停刷新" : "继续刷新"}</button></div>` +
      (shown.length
        ? shown
            .map(
              (e) =>
                `<div class="msg"><time>${new Date(e.created * 1000).toTimeString().slice(0, 8)} · #${e.id}${by[e.initiator]?.initiative ? " · 自主研究" : ""}${e.src_ip && by[e.src]?.gateway === e.src_ip ? " · 出口 " + esc(e.src_ip) : ""}</time><b>${messageLabel(e.src)} → ${messageLabel(e.dst)}</b><p>${esc(e.body)}</p></div>`,
            )
            .join("")
        : '<p class="note">暂无消息。开始实验后，节点间的对话会显示在这里。</p>');
  }
  const keepBook = $("savedPeers")?.open && d.dataset.node === n?.id;
  const keepReport = $("report")?.open && d.dataset.node === n?.id;
  d.innerHTML = html;
  d.dataset.node = n?.id || "";
  if ($("savedPeers")) {
    $("savedPeers").open = !!keepBook;
    $("savedPeers").onclick = e => {
      const peer = e.target.closest("[data-peer]")?.dataset.peer;
      if (peer) openView("feed",peer);
    };
  }
  if (keepReport && $("report")) $("report").open = true;
  d.scrollTop = top;
  $("pick").onchange = (e) => {
    if (tab === "tasks") {
      selected = e.target.value;
      openView(tab);
    } else openView(tab, e.target.value);
  };
  if($("nodeModel")) $("nodeModel").onclick=()=>editNodeModel(n);
  if($("actorEvents"))$("actorEvents").onclick=()=>jumpHistory({actor:n.id});
  if($("taskHistory"))$("taskHistory").onclick=()=>jumpHistory({kind:"tasks",owner:n.id});
  if (n)
    $("toggle").onclick = () =>
      update({ op: "pause", node: n.id, value: !n.paused });
  if (n && n.role !== "user")
    for (let [id, k] of [
      ["up", 1],
      ["down", -1],
    ])
      $(id).onclick = () =>
        update({ op: "capacity", node: n.id, value: n.capacity + k });
  if (tab === "tasks") $("conversation").onclick = () => openView("feed", n.id);
  else
    $("follow").onclick = () => {
      follow = !follow;
      frozen = follow ? [] : [...events];
      render();
    };
}
function setText(el, value) {
  if (el.textContent !== String(value)) el.textContent = value;
}
function render() {
  let ns = state.nodes,
    pub = ns.filter((n) => n.role === "public"),
    sum = (l, k) => l.reduce((s, n) => s + n[k], 0);
  drawPicker();
  renderStudy(state.study_metrics);
  drawRate();
  if (state.pair) {
    const p = state.pair, connected = p.arm === "ioa";
    let card = $("pairRun");
    if (!card) {
      card = document.createElement("div");
      card.id = "pairRun";
      $("intro").prepend(card);
    }
    card.innerHTML = `本组 RPM ${state.rpm.local_actual} · 两组共享限额<br>工作记录 ${p.work} · 用户操作 ${p.user_decisions}`;
  }
  $("status").textContent = state.error
    ? "异常停止"
    : state.status === "idle" && state.completed ? "已完成"
    : state.status === "running" && state.settling ? "研究收尾中"
    : { idle: state.elapsed ? "已停止" : "待启动", running: "运行中", stopping: "正在结束" }[state.status];
  $("status").className = state.status;
  $("timer").textContent = [
    Math.floor(state.elapsed / 3600),
    Math.floor(state.elapsed / 60) % 60,
    state.elapsed % 60,
  ]
    .map((n) => String(n).padStart(2, "0"))
    .join(":");
  const finished = state.completed && state.status === "idle";
  const action = state.status === "idle" && state.elapsed ? "继续" : "开始";
  const startLabel = finished ? (state.mode === "fixture" ? "重新演示" : "已完成") :
    action + (state.mode === "fixture" ? "演示" : "实验");
  if ($("start").textContent !== startLabel)
    $("start").innerHTML = icon(finished && state.mode === "model" ? "check" : "play", 14) + startLabel;
  $("start").disabled = managing || state.status !== "idle" || (finished && state.mode === "model");
  $("start").title = finished && state.mode === "model" ? "清单已结束，可从实验菜单新建实验" : "";
  $("profilesButton").disabled = !state.profiles;
  renderWorkers();
  $("stop").disabled = state.status !== "running";
  $("stats").innerHTML = [
    ["nodes", "启用节点", ns.filter((n) => !n.paused).length, ns.length],
    ["pulse", "对外并发", sum(pub, "remote_active"), sum(pub, "capacity")],
    ["queue", "公共排队", pub.reduce((s,n) => s + waitingCount(n, true), 0)],
    ["msg", "传递消息", state.messages],
    ...(ns.some(n => n.failed) ? [["queue", "待重试消息", sum(ns, "failed")]] : []),
    [
      "done",
      "已结束委托",
      ns.reduce((v,n) => v + (n.agenda ? Math.min(n.done,n.agenda.length) : 0),0),
      ns.reduce((v,n) => v + (n.agenda?.length || 0),0),
    ],
    ... (pub.some(n => n.initiative) ? [
      ["done", "已完成自主研究", pub.reduce((s,n) => s + (n.initiative?.done || 0), 0)],
    ] : []),
  ]
    .map(
      ([k, l, v, t]) =>
        `<div class="stat">${icon(k, 18)}${l}<strong>${v}${t ? "<small> / " + t + "</small>" : ""}</strong></div>`,
    )
    .join("");
  for (const t of tabs)
    $(t).classList.toggle("selected", t === tab);
  for (let n of ns) {
    let el = $("n-" + n.id);
    el.classList.toggle("busy", !!n.active);
    el.classList.toggle("paused", !!n.paused);
    el.classList.toggle("failed", !!n.failed);
    el.classList.toggle("chosen", (tab === "tasks" ? selected : filter) === n.id);
    renderNodeActivity(n, el);
    const entry = $("entry-" + n.id);
    if (n.role === "public") {
      const waiting = waitingCount(n, true);
      setText(entry.querySelector("small"), n.paused ? "暂停" : waiting ? "排队 " + waiting : n.failed ? "重试 " + n.failed : n.queue ? "待处理 " + n.queue : "");
      setText(entry.querySelector("em"), n.remote_active + " / " + n.capacity);
      if (entry.title !== el.title) entry.title = el.title;
    } else if (n.agenda) {
      const done = Math.min(n.done, n.agenda.length);
      entry.title = agendaDone(n) ? "清单已结束" : "查看任务清单";
      entry.querySelector(".track i").style.width = (100 * done / (n.agenda.length || 1)) + "%";
      setText(entry.querySelector("em"), agendaDone(n) ? "已结束" : n.paused ? "暂停" : done + " / " + n.agenda.length);
    }
  }
  $("phaseKey").hidden = state.mode !== "model";
  if (state.mode==="model") {
    const lanes=ns.flatMap(n=>n.activity||[]);
    const counts={infer:0,tool:0,rpm_wait:0,idle:0,inbox:sum(ns,"queue")};
    for(const a of lanes) if(a.phase in counts)counts[a.phase]++;
    counts.idle=$("nodes").querySelectorAll('.slots [data-phase="idle"]').length;
    for(const el of $("phaseKey").children)setText(el.querySelector("b"),counts[el.dataset.phase]);
  }
  details();
}
const openDemo = new URLSearchParams(location.search).get("demo") === "1";
function update(data, onFailure = toast) {
  if (data && state) data = { view: viewID(state), ...data };
  let received = false;
  sync = sync
    .then(async () => {
      const since = cursor;
      const view = state ? "&view=" + encodeURIComponent(viewID(state)) : openDemo ? "&view=fixture" : "";
      let r = await fetch(
        API + (data ? "/control" : "/state") + "?since=" + since + view,
        data
          ? {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify(data),
            }
          : {},
      );
      if (!r.ok) {
        const info = await r.json().catch(() => ({}));
        onFailure(info.error || "操作失败，请检查后端状态");
        return;
      }
      const next = await r.json();
      received = true;
      const init =
          !state ||
          viewID(state) !== viewID(next) ||
          state.nodes.length !== next.nodes.length ||
          next.nodes.some(n => !by[n.id]) ||
          state.messages > next.messages ||
          (state.social == null) !== (next.social == null) || state.social > next.social;
      if (init) {
        events = [];
        if (deletion.open) deletion.close();
        if ($("profilesDialog").open) $("profilesDialog").close();
        if ($("workersDialog").open) $("workersDialog").close();
        if ($("modelDialog").open) $("modelDialog").close();
        follow = true;
        frozen = [];
        last = "";
        cursor = -1;
      }
      const contactsChanged = !init && next.nodes.some(n=>n.initial_contacts &&
        n.contacts.join(",")!==by[n.id].contacts.join(","));
      const previousSocial = init ? null : state.social;
      state = next;
      window.dispatchEvent(new CustomEvent("ioa:knowledge", {
        detail: { mode: next.mode, experiment: next.experiment, graph: next.knowledge_graph ?? null },
      }));
      by = Object.fromEntries(state.nodes.map((n) => [n.id, n]));
      $("community").hidden = state.social == null;
      if (init && tab==="community") {
        if (state.social==null) {
          tab="home";
          $("intro").hidden=false;
        }
        showCommunity();
      }
      if (init) {
        if (!by[selected]?.agenda) selected = state.nodes.find(n => n.agenda)?.id;
        if (!by[filter]) filter = "";
        coords = {};
        zoom = 1;
        pan = [0, 0];
        build();
      }
      if (init || state.social !== previousSocial) updateCommunityMap(previousSocial);
      for (let e of state.events) {
        if (e.id <= cursor) continue;
        cursor = e.id;
        events.unshift(e);
        if (!init) animate(e);
      }
      events.length = Math.min(events.length, 150);
      if (contactsChanged || state.events.length) drawLinks();
      $("link").textContent = "后端已连接";
      $("link").className = "";
      render();
      return next;
    })
    .catch((e) => {
      console.error(e);
      if (received) {
        $("link").textContent = "页面更新失败";
        $("link").className = "off";
        return;
      }
      if (data) onFailure("未连接到后端，请重试");
      $("link").textContent = "连接中断";
      $("link").className = "off";
      $("start").disabled = $("stop").disabled = $("mode").disabled = true;
      pickerSignature = "";
      showRateOffline();
    });
  return sync;
}
async function poll() {
  await update();
  setTimeout(poll, 550);
}
window.addEventListener("DOMContentLoaded", poll);
