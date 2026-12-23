const $ = (s) => document.getElementById(s),
  API = "http://127.0.0.1:18765";
const icons = {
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
  selected = "mei",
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
    "<h3>控制网络</h3><p>本地演示使用固定动作，模型实验会持续调用模型。两种模式分别保存记录。结束后可接着运行，关闭网页不会结束实验。</p><p>点击用户查看任务，点击其他节点查看消息和调整容量。暂停后仍可收信，已接手的工作会做完。公共智能体的每格代表一个可服务的 IP，减容不会中断已有请求。</p><p>每批 6 项任务，完成后自动循环。消息流只显示节点间的通信。</p>",
  );
$("start").innerHTML = icon("play", 14) + "开始实验";
$("stop").innerHTML = icon("stop", 14) + "结束";
$("start").onclick = () => {
  if (state.mode === "model" && !state.ready) {
    modal(
      "<h3>请先配置模型</h3>在后端设置 IOA_BASE_URL、IOA_MODEL 和 IOA_API_KEY，并安装对应适配器。重启后端后再开始实验。",
    );
  } else update({ op: "start" });
};
$("stop").onclick = () => update({ op: "stop" });
$("mode").onchange = (e) => update({ op: "mode", mode: e.target.value });
function progress(n) {
  let l = n.agenda.length;
  return [
    Math.floor(Math.max(0, n.done - (n.current ? 0 : 1)) / l) + 1,
    n.done % l === 0 && n.done && !n.current ? l : n.done % l,
  ];
}
const $aside = document.querySelector("aside");
let frozen = [];
let coords = {},
  zoom = 1,
  pan = [0, 0],
  drag,
  filter = "";
const canvas = $("canvas");
function build() {
  $("nodes").innerHTML = state.nodes
    .map(
      (n) =>
        `<button class="node ${n.role}" id="n-${n.id}" data-node="${n.id}"><span class="caption">${esc(n.label)}<span class="meta"></span></span></button>`,
    )
    .join("");
  draw();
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
  function put(n, u, v, d) {
    const x = cx + rx * u,
      y = cy + ry * v,
      el = $("n-" + n.id);
    coords[n.id] = { x, y };
    el.toggleAttribute("data-above", n.role === "user" && v < -0.45);
    el.toggleAttribute("data-side", n.role === "personal" && v > 0.35);
    el.toggleAttribute("data-west", u < 0);
    el.style.cssText = `left:${x}px;top:${y}px;--d:${d * scale}px`;
  }
  const narrow = w < 510;
  const pairs = [
    [-0.59, -0.77, -0.39, -0.54],
    [0.5, -0.8, 0.31, -0.59],
    [0.99, -0.14, 0.67, 0.005],
    [0.63, 0.76, 0.42, 0.49],
    [-0.48, 0.88, -0.32, 0.575],
    [-0.98, 0.04, -0.68, -0.1],
  ];
  users.forEach((n, i) => {
    let [x, y, u, v] = pairs[i];
    if (narrow) {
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
  if (publics.length === 3) {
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
  let links = "";
  for (let p of helpers) {
    links += `<path data-pair="${p.owner} ${p.id}" d="${route(p.owner, p.id)}" class="pair-link"/>`;
    for (let n of publics) {
      if (p.contacts && !p.contacts.includes(n.id)) continue;
      links += `<path data-pair="${p.id} ${n.id}" d="${route(p.id, n.id)}" class="service-link"/>`;
    }
  }
  $("space").innerHTML = `<g fill="none">${links}</g><g id="flights"></g>`;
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
  let color = `var(--${by[e.src].service_mode === "individual" ? "individual" : by[e.src].role}-tone)`;
  g.innerHTML = `<path d="${path}" stroke="${color}" fill="none" stroke-width="1.4" opacity=".82"/><g><circle r="9" fill="${color}" opacity=".12"/><circle r="5" fill="${color}" opacity=".85"/><circle r="2" fill="white"/><animateMotion begin="indefinite" dur="1.05s" path="${path}" fill="freeze"/></g>`;
  $("flights").append(g);
  g.querySelector("animateMotion").beginElement();
  setTimeout(() => g.remove(), 1080);
}
function illuminate(id) {
  for (let line of $("space").querySelectorAll("[data-pair]")) {
    line.style.opacity = id
      ? line.dataset.pair.split(" ").includes(id)
        ? ".88"
        : line.classList.contains("pair-link")
          ? ".38"
          : ".18"
      : "";
  }
}
$("nodes").onpointerover = (e) =>
  illuminate(e.target.closest("button")?.dataset.node);
$("nodes").onpointerout = (e) => {
  if (!e.relatedTarget?.closest?.("button")) illuminate(null);
};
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
    } else zoom = Math.max(0.75, Math.min(2, zoom * k));
    draw();
  };
}
function openView(t, node = "") {
  tab = t;
  filter = node;
  follow = true;
  last = "";
  setPanel(true);
  $("intro").hidden = t !== "home";
  $("detail").hidden = t === "home";
  $("detail").scrollTop = 0;
  if (state) render();
}
for (const t of ["home", "tasks", "feed"]) {
  $(t).onclick = () => openView(t);
}
function setPanel(show) {
  $aside.hidden = !show;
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
    zoom = Math.min(2, Math.max(0.75, zoom * Math.exp(-e.deltaY * 0.001)));
    draw();
  },
  { passive: false },
);

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") setPanel(false);
});
$("nodes").onclick = (e) => {
  let id = e.target.closest("button")?.dataset.node;
  if (!id) return;
  if (by[id].agenda) {
    selected = id;
    openView("tasks");
  } else openView("feed", id);
};
function details() {
  if (tab === "home") return;
  let n = tab === "tasks" ? by[selected] : by[filter];

  const d = $("detail");
  let sig = [
    tab,
    n?.id,
    n?.paused,
    n?.done,
    n?.capacity,
    n?.active,
    n?.queue,
    n?.current,
    n?.failed,n?.awaiting_owner,n?.remote_active,
    tab === "feed" && follow ? cursor : 0,
    follow,
  ].join("|");
  if (last === sig) return;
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
    html += `<div class="tools"><button id="toggle">${icon(n.paused ? "play" : "pause", 13)}${n.paused ? "恢复" : "暂停"}</button>${n.failed ? "重试中" : n.paused ? "已暂停" : n.active ? "处理中 " + n.active : "空闲"} · 排队 ${n.queue}</div>`;
    if (n.role!=="user"){
      if (n.role === "public") html += `<div class="line">${n.service_mode === "individual" ? "人格型" : "机构型"}<span>${n.context_policy === "peer" ? "每位联系人固定会话" : "按需新建会话"}</span></div>`;
      html+=`<div class="line">共享记忆 ${n.shared_memory?"已开启":"已关闭"}<span>外部处理中 ${n.remote_active}</span></div>`
      html += `<div class="line">工作空间<span>${n.service_mode === "individual" ? "本节点共用" : "按会话隔离"}</span></div>`;
      if(n.lan) html+=`<div class="line">${esc(n.lan)}<span>${n.published?"已公开":"仅内网"}</span></div><div class="line">公共出口<span>${esc(n.gateway)}</span></div>`
      if(n.contacts) html+=`<div class="line">通讯录 ${n.contacts.length} 个智能体<span>等待转交回复 ${n.delegating}</span></div>`
      if(n.role==="personal") html+=`<div class="line">主人通道 · ${n.owner_active?"处理中":"空闲"}<span>待确认 ${n.awaiting_owner}</span></div>`
    }
    if (n.role !== "user")
      html += `<div class="tools">外部并发容量<span class="spacer"></span><button id="down" aria-label="降低容量" ${n.capacity <= 1 ? "disabled" : ""}>−</button>${n.capacity}<button id="up" aria-label="增加容量" ${n.capacity >= 32 ? "disabled" : ""}>+</button></div>`;
  }
  if (tab === "tasks") {
    let [r, d] = progress(n);
    html +=
      `<div class="line">第 ${r} 轮<span>已完成 ${d} / ${n.agenda.length}</span></div>` +
      n.agenda
        .map(
          (x, i) =>
            `<div class="task ${i < d ? "complete" : i === d && n.current ? "current" : ""}"><b>${i < d ? "✓" : "0" + (i + 1)}</b>${esc(x)}</div>`,
        )
        .join("") +
      '<button id="conversation">查看消息</button>';
  } else {
    let shown = (follow ? events : frozen).filter(
      (e) => !filter || [e.src, e.dst].includes(filter),
    );
    html +=
      `<div class="tools">最新消息<span class="spacer"></span><button id="follow">${follow ? "暂停刷新" : "继续刷新"}</button></div>` +
      (shown.length
        ? shown
            .map(
              (e) =>
                `<div class="msg"><time>${new Date(e.created * 1000).toTimeString().slice(0, 8)} · #${e.id}${e.src_ip && by[e.src]?.gateway === e.src_ip ? " · 出口 " + esc(e.src_ip) : ""}</time><b>${esc(by[e.src]?.label)} → ${esc(by[e.dst]?.label)}</b><p>${esc(e.body)}</p></div>`,
            )
            .join("")
        : '<p class="note">暂无消息。开始实验后，节点间的对话会显示在这里。</p>');
  }
  d.innerHTML = html;
  d.scrollTop = top;
  $("pick").onchange = (e) => {
    if (tab === "tasks") {
      selected = e.target.value;
      openView(tab);
    } else openView(tab, e.target.value);
  };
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
function render() {
  let ns = state.nodes,
    pub = ns.filter((n) => n.role === "public"),
    sum = (l, k) => l.reduce((s, n) => s + n[k], 0);
  $("mode").value = state.mode;
  $("status").textContent = state.error
    ? "异常停止"
    : { idle: "待启动", running: "运行中", stopping: "正在结束" }[state.status];
  $("status").className = state.status;
  $("timer").textContent = [
    Math.floor(state.elapsed / 3600),
    Math.floor(state.elapsed / 60) % 60,
    state.elapsed % 60,
  ]
    .map((n) => String(n).padStart(2, "0"))
    .join(":");
  $("mode").disabled = $("start").disabled = state.status !== "idle";
  $("stop").disabled = state.status !== "running";
  $("stats").innerHTML = [
    ["nodes", "启用节点", ns.filter((n) => !n.paused).length, ns.length],
    ["pulse", "公共并发", sum(pub, "active"), sum(pub, "capacity")],
    ["queue", "公共排队", sum(pub, "queue")],
    ["msg", "传递消息", state.messages],
    [
      "done",
      "完成任务",
      sum(
        ns.filter((n) => n.agenda),
        "done",
      ),
    ],
  ]
    .map(
      ([k, l, v, t]) =>
        `<div class="stat">${icon(k, 18)}${l}<strong>${v}${t ? "<small> / " + t + "</small>" : ""}</strong></div>`,
    )
    .join("");
  for (let t of ["home", "tasks", "feed"])
    $(t).classList.toggle("selected", t === tab);
  for (let n of ns) {
    let el = $("n-" + n.id);
    el.className =
      "node " +
      n.role +
      (n.service_mode === "individual" ? " individual" : "") +
      (n.active ? " busy" : "") +
      (n.paused ? " paused" : "") +
      (n.failed ? " failed" : "") +
      ((tab === "tasks" ? selected : filter) === n.id ? " chosen" : "");
    el.title =
      n.label +
      " · " +
      (n.ip || "主人通道") +
      " · " +
      (n.paused ? "已暂停" : "处理中 " + n.active) +
      " · 排队 " +
      n.queue;
    el.setAttribute("aria-label", n.label);
    let meta = el.querySelector(".meta");
    if (n.role==="personal")meta.textContent=n.awaiting_owner?"待主人确认 "+n.awaiting_owner:""
    if (n.agenda) {
      let [, d] = progress(n);
      meta.innerHTML = `<span class="meter"><span class="track"><i style="width:${(100 * d) / n.agenda.length}%"></i></span>${d}/${n.agenda.length}</span>`;
    }
    if (n.role === "public") {
      meta.innerHTML =
        '<span class="slots">' +
        Array.from(
          { length: Math.max(n.capacity, n.active) },
          (_, i) => '<i class="' + (i < n.active ? "used" : "") + '"></i>',
        ).join("") +
        `</span><small>${n.active}/${n.capacity} · 排队 ${n.queue}</small>`;
    }
  }
  $("summary").innerHTML = pub
    .map(
      (n) =>
        `<button class="entry public${n.service_mode === "individual" ? " individual" : ""}" data-node="${n.id}"><i class="key"></i>${esc(n.label)}<span class="grow"></span><small>${n.paused ? "暂停" : "排队 " + n.queue}</small><em>${n.active} / ${n.capacity}</em></button>`,
    )
    .join("");
  $("people").innerHTML = ns
    .filter((n) => n.agenda)
    .map((n) => {
      const [r, d] = progress(n);
      return `<button class="entry user" data-node="${n.id}" title="第 ${r} 轮"><i class="key"></i>${esc(n.label)}<span class="track"><i style="width:${(100 * d) / n.agenda.length}%"></i></span><em>${n.paused ? "暂停" : d + " / " + n.agenda.length}</em></button>`;
    })
    .join("");
  details();
}
function update(data) {
  sync = sync
    .then(async () => {
      let reset = data?.op === "mode",
        since = reset ? -1 : cursor;
      let r = await fetch(
        API + (data ? "/control" : "/state") + "?since=" + since,
        data
          ? {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify(data),
            }
          : {},
      );
      if (!r.ok) {
        toast("操作失败，请检查后端状态");
        return;
      }
      let next = await r.json(),
        init =
          !state ||
          state.mode !== next.mode ||
          state.nodes.length !== next.nodes.length ||
          state.messages > next.messages ||
          reset;
      if (init) {
        events = [];
        follow = true;
        frozen = [];
        last = "";
        cursor = -1;
      }
      state = next;
      by = Object.fromEntries(state.nodes.map((n) => [n.id, n]));
      if (init) build();
      for (let e of state.events) {
        if (e.id <= cursor) continue;
        cursor = e.id;
        events.unshift(e);
        if (!init) animate(e);
      }
      events.length = Math.min(events.length, 150);
      $("link").textContent = "后端已连接";
      $("link").className = "";
      render();
    })
    .catch((e) => {
      console.error(e);
      $("link").textContent = "连接中断";
      $("link").className = "off";
      $("start").disabled = $("stop").disabled = true;
    });
  return sync;
}
async function poll() {
  await update();
  setTimeout(poll, 550);
}
poll();
