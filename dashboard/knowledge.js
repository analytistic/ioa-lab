import {
  loadGraph,
  relations,
  graphBinding,
  types,
  clusters,
} from "./knowledge-model.js?v=9";
import { Sky } from "./knowledge-sky.js?v=8";

const $ = (id) => document.getElementById("kg" + id);
const dock = $("Dock"),
  query = $("Query"),
  results = $("Matches"),
  detail = $("Inspector");
const sky = new Sky($("Sky"), $("Tip"), select);
const fmt = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 8 });
const num = (n) => fmt.format(n);
const elem = (tag, text, cls) => {
  const n = document.createElement(tag);
  if (text != null) n.textContent = text;
  if (cls) n.className = cls;
  return n;
};
const button = (text, handler, cls) => {
  const n = elem("button", text, cls);
  n.type = "button";
  n.onclick = handler;
  return n;
};
let mode,
  experiment,
  binding,
  graph,
  preview = false,
  follow = true,
  selected,
  timer,
  request;
const trail = [];
let initialKey = new URLSearchParams(location.search).get("knowledge");
const currentDay = () => preview ? graph.end : Math.min(graph.end, binding.day);
const name = () => experiment || "本地演示";
const dayText = (d) => "第 " + d + " 天";

function sync(next) {
  const b = graphBinding(next.experiment, next.graph);
  if (b) {
    b.composed = !!next.graph.composed;
    b.initial = !!next.graph.initial;
  }
  const switched =
    mode !== next.mode ||
    experiment !== next.experiment ||
    b?.digest !== binding?.digest ||
    b?.composed !== binding?.composed;
  const previous = binding;
  mode = next.mode;
  experiment = next.experiment;
  binding = b;
  if (switched) {
    openView(mode === "fixture" && !binding);
    return;
  }
  if (graph && !preview && (previous?.day !== b.day || previous?.initial !== b.initial)) {
    if (follow) render(currentDay());
    else showClock();
  }
}
window.addEventListener("ioa:knowledge", (e) => sync(e.detail));

function clear() {
  pause();
  request?.abort();
  graph = null;
  trail.length = 0;
  closeReader();
  selected = null;
  sky.setGraph(null);
  sky.ctx.clearRect(0, 0, sky.canvas.width, sky.canvas.height);
  detail.replaceChildren();
  $("Selection").hidden = true;
  searchPanel(false);
  $("Find").hidden = true;
  $("Body").hidden = true;
  $("Notice").hidden = false;
}

function notice(title, note, canPreview = false) {
  $("NoticeTitle").textContent = title;
  $("Note").textContent = note;
  $("Preview").hidden = !canPreview;
}
async function openView(isPreview) {
  clear();
  preview = isPreview;
  follow = true;
  $("Mode").textContent = preview ? "构题预览" : binding?.initial ? "起始日预览" : name();
  $("Mode").title = preview
    ? "独立资料，仅供查看，未计入本次运行"
    : "当前实验的任务知识";
  $("Return").hidden = !preview || mode === "fixture";
  if (!preview && !binding) {
    notice("未绑定任务资料", "", true);
    return;
  }
  notice("读取图谱…", "");
  const controller = new AbortController();
  request = controller;
  try {
    const loaded = await loadGraph(
      preview ? "preview" : binding.digest,
      controller.signal,
      !preview && binding.composed,
    );
    if (controller.signal.aborted) return;
    if (!preview && binding.day > loaded.end)
      throw Error("实验时间已超出这份资料的日期范围");
    graph = loaded;
    if (preview && !graph.isComposed) throw Error("没有可用的合成知识");
    if (preview) $("Mode").textContent = "合成知识 · 预览";
    $("Notice").hidden = true;
    $("Body").hidden = false;
    $("Find").hidden = false;
    sky.setGraph(graph);
    $("Day").max = graph.end;
    $("Day").disabled = graph.end <= 1;
    render(currentDay());
    if (initialKey && preview && graph.isComposed) {
      const hit = graph.search(initialKey, 1)[0];
      initialKey = null;
      if (hit) {
        if (document.body.classList.contains("closed"))
          document.getElementById("panel").click();
        expand(true);
        select(hit, true);
      }
    }
  } catch (err) {
    if (controller.signal.aborted) return;
    clear();
    notice("图谱暂不可用", err.message);
  }
}

function showClock() {
  const now = currentDay();
  const detached = !preview && now !== graph.day;
  $("Now").hidden = !detached;
  if (detached) {
    $("Now").style.setProperty("--today", (now - 1) / Math.max(1, graph.end - 1));
  }
  if (!preview) {
    $("Mode").textContent = detached
      ? (graph.day > now ? "未来预览" : "历史回看") + " · 当前" + dayText(now)
      : binding.initial ? "起始日预览" : name();
    $("Mode").title = "仅切换查看日期，实验时钟和智能体的资料权限保持不变";
  }
}
function render(day) {
  graph.at(day);
  const d = graph.day;
  $("Day").value = d;
  $("Day").style.setProperty(
    "--progress",
    (100 * (d - 1)) / Math.max(1, graph.end - 1) + "%",
  );
  $("Day").setAttribute("aria-valuetext", dayText(d));
  $("DayLabel").textContent = "第 " + d + " / " + graph.end + " 天";
  showClock();
  $("Delta").textContent = "新增 " + num(graph.added);
  $("Follow").textContent = preview
    ? follow
      ? "最新资料"
      : "回到最新"
    : follow
      ? "跟随当前"
      : "回到当前";
  $("Follow").disabled = follow;
  $("Prev").disabled = d <= 1;
  $("Next").disabled = d >= graph.end;
  $("Play").disabled = graph.end <= 1;
  const cross = graph.groups.get("cross") || 0;
  $("CrossKey").hidden = !cross;
  if (graph.isComposed) {
    const topics = new Set(graph.visible.map((n) => n.scope));
    $("Counts").textContent =
      num(graph.visible.length) +
      " 条知识 · " +
      topics.size +
      " 个主题" +
      (cross ? " · 跨域 " + num(cross) : "");
  } else $("Counts").textContent = num(graph.visible.length) + " 个节点";
  if (selected?.first > d) selected = null;
  for (let i = trail.length - 1; i >= 0; i--)
    if (!selected || trail[i].first > d) trail.splice(i, 1);
  sky.select(selected);
  inspect();
  if (!results.hidden) match();
}
function pause() {
  clearTimeout(timer);
  timer = null;
  $("Play").textContent = "▶";
  $("Play").setAttribute("aria-label", "播放时间轴");
}
function seek(day, live = false) {
  pause();
  follow = live;
  render(Math.max(1, Math.min(day, graph.end)));
}
function play() {
  if (timer) {
    pause();
    return;
  }
  follow = false;
  if (graph.day === graph.end) render(1);
  $("Play").textContent = "Ⅱ";
  $("Play").setAttribute("aria-label", "暂停时间轴");
  function tick() {
    if (!graph || graph.day >= graph.end) {
      pause();
      return;
    }
    timer = setTimeout(() => {
      render(graph.day + 1);
      tick();
    }, 205);
  }
  tick();
}
function select(n, reveal = false, back = false) {
  if (!graph || n.first > graph.day) return;
  pause();
  if (!back && selected && selected !== n && n.kind === "composed")
    trail.push(selected);
  selected = n;
  searchPanel(false);
  sky.select(n, reveal || n.kind === "composed");
  inspect();
  detail.scrollTop = 0;
}
function format(v) {
  const val = v.value;
  if (typeof val === "number") return num(val);
  if (Array.isArray(val)) return val.join(" · ");
  return String(val).replaceAll("|", " / ");
}
function badge(v, d) {
  if (v.kind === "withdraw") return "已撤回";
  if (v.from > d) return "待生效 · " + dayText(v.from);
  if (v.kind === "local" || v.kind === "amend" || v.kind === "policy")
    return "生效中";
  return "已公开";
}
function line(parent, label, text) {
  const row = elem("div", null, "kg-row");
  row.append(elem("span", label), elem("span", text));
  parent.append(row);
}
function locationName(loc) {
  if (loc.startsWith("page")) return "第 " + loc.slice(4) + " 页";
  return "第 " + loc.slice(1) + (loc.startsWith("L") ? " 行" : " 段");
}
const reader = $("Reader");
function closeReader() {
  if (reader.open) reader.close();
  $("DocText").replaceChildren();
}
$("DocClose").onclick = closeReader;
reader.onclose = () => {
  $("DocText").replaceChildren();
  $("DocContext").onclick = $("DocTarget").onclick = null;
};
function showEdition(node) {
  pause();
  const doc = graph.edition(node);
  if (!doc) return;
  $("DocTitle").textContent = doc.title;
  $("DocMeta").textContent =
    "机构资料  /  " + dayText(doc.day) + "  /  " + doc.host;
  $("DocNode").textContent = node.concept + " · 第 " + (doc.target + 1) + " 行";
  const body = $("DocText");
  const rows = doc.lines.map(({ text, addition }, i) => {
    const el = elem("p", text, addition ? "kg-insert" : "");
    if (i === doc.target) el.classList.add("kg-target");
    if (i === doc.anchor) el.classList.add("kg-anchor");
    if (!text.trim()) el.hidden = true;
    return el;
  });
  body.replaceChildren(...rows);
  const jump = (i) => {
    const row = rows[i];
    body.scrollTop +=
      row.getBoundingClientRect().top -
      body.getBoundingClientRect().top -
      Math.max(16, (body.clientHeight - row.offsetHeight) / 2);
  };
  $("DocContext").hidden = doc.anchor < 0;
  $("DocContext").onclick = () => jump(doc.anchor);
  $("DocTarget").onclick = () => jump(doc.target);
  reader.showModal();
  jump(doc.target);
}

const tones = ["var(--kg-b)", "var(--kg-r)", "var(--kg-f)", "var(--kg-x)"];
function connections(heading, items) {
  if (!items.length) return;
  const section = elem("section", null, "kg-edges");
  section.append(elem("div", heading + " · " + items.length, "kg-sub"));
  for (const { node, reason } of items) {
    const row = button("", () => select(node, true), "kg-edge");
    row.style.setProperty("--edge-color", tones[node.tone]);
    row.append(
      elem("span", node.concept, "kg-edge-title"),
      elem("small", dayText(node.first)),
      elem("span", reason, "kg-reason"),
    );
    row.onpointerenter = row.onfocus = () => sky.highlight(node);
    row.onpointerleave = row.onblur = () => sky.highlight(null);
    section.append(row);
  }
  detail.append(section);
}
function inspectKnowledge(n) {
  const v = n.current.value;
  const doc = graph.editions[v.host];
  const meta = elem("div", null, "kg-node-meta");
  meta.append(
    elem("span", n.key + "  /  " + v.label, "kg-domain"),
    elem("span", dayText(n.first)),
  );
  detail.style.setProperty("--kg-active", tones[n.tone]);
  detail.append(
    meta,
    elem("h3", n.concept),
    elem("div", n.scope, "kg-node-scope"),
    elem("div", n.meaning, "kg-meaning"),
  );
  if (doc) {
    const source = button("", () => showEdition(n), "kg-edition");
    source.title = doc.title + " · " + v.host;
    source.setAttribute("aria-label", "查看机构资料 " + doc.title);
    source.append(
      elem("span", "机构资料 · " + locationName(v.position) + "后"),
      elem("span", "查看全文 ↗"),
      elem("strong", doc.title),
    );
    detail.append(source);
  } else {
    const fallback = elem("details");
    fallback.append(
      elem("summary", "机构说明 · " + v.host),
      elem("div", v.bulletin, "kg-meaning"),
    );
    detail.append(fallback);
  }
  const { uses, usedBy, shared } = relations(n);
  connections("用到的前置知识", uses);
  connections("由此合成的知识", usedBy);
  connections("共用依据的知识", shared);
  if (!uses.length && !usedBy.length && !shared.length)
    detail.append(elem("div", "截至这一天还没有相邻知识。", "kg-hint"));
}
function versionBlock(v, isPending) {
  if (v.kind === "criterion" || v.kind === "method") {
    const bulletin = elem("details");
    bulletin.append(
      elem("summary", "机构说明（英文）"),
      elem("div", v.value.bulletin, "kg-meaning"),
    );
    detail.append(
      elem("div", "应用", "kg-sub"),
      elem("div", v.value.check, "kg-meaning"),
      bulletin,
    );
    return;
  }
  if (v.kind === "measure") return;
  if (v.kind === "concept") {
    detail.append(
      elem("div", "依据", "kg-sub"),
      elem("div", v.value, "kg-meaning"),
    );
    return;
  }
  const wrap = elem("div", null, "kg-version" + (isPending ? " pending" : ""));
  const head = elem("div", null, "kg-between");
  head.append(
    elem("span", dayText(v.day) + " 公布"),
    elem("b", badge(v, graph.day)),
  );
  wrap.append(head, elem("strong", format(v)));
  if (v.from !== v.day && !isPending)
    wrap.append(elem("small", dayText(v.from) + " 起执行"));
  detail.append(wrap);
}

function related(list, up) {
  if (!list.length) return;
  const section = elem("div", null, "kg-connections");
  section.append(
    elem(
      "div",
      (up ? "相关依据" : "后续引用") + " · " + num(list.length),
      "kg-sub",
    ),
  );
  const batch = 8;
  let count = 0;
  const append = () => {
    more.remove();
    for (const e of list.slice(count, count + batch)) {
      const other = up ? e.parent : e.child;
      const label = e.relation === "同期公开公告" ? "同期公告" : e.relation;
      const btn = button("", () => select(other.node, true), "kg-neighbor");
      btn.append(
        elem("span", label),
        elem("span", other.node.title),
        elem("span", "↗"),
      );
      btn.title = other.node.title + " · " + dayText(other.day);
      section.append(btn);
    }
    count += batch;
    if (count < list.length) section.append(more);
  };
  const more = button("显示更多", append, "kg-more");
  append();
  detail.append(section);
}
function inspect() {
  const n = selected;
  detail.replaceChildren();
  $("Selection").hidden = !n;
  if (!n) return;
  $("Back").hidden = !trail.length;
  if (n.kind === "composed") return inspectKnowledge(n);
  detail.style.setProperty("--kg-active", tones[n.tone]);
  detail.append(
    elem(
      "div",
      clusters[n.group][0] + "  /  " + (types[n.kind] || n.kind),
      "kg-domain",
    ),
    elem("h3", n.concept),
    elem("div", n.meaning, "kg-meaning"),
  );
  if (n.scope)
    line(detail, n.kind === "local" ? "适用对象" : "适用范围", n.scope);
  if (n.current) versionBlock(n.current, false);
  if (n.pending) versionBlock(n.pending, true);
  const v = n.current || n.pending;
  const source = v.source;
  if (
    /^https:\/\/(www\.federalreserve\.gov|numpy\.org|pypi\.org|www\.ndrc\.gov\.cn|www\.stats\.gov\.cn|www\.mee\.gov\.cn|www\.court\.gov\.cn|aclanthology\.org|huggingface\.co)\//.test(
      source,
    )
  ) {
    const link = elem("a", new URL(source).hostname + " ↗");
    link.href = source;
    link.rel = "noopener noreferrer";
    link.target = "_blank";
    line(detail, "资料来源", "");
    detail.lastElementChild.lastElementChild.append(link);
  } else line(detail, "资料来源", source);
  line(detail, "首次出现", dayText(n.first));
  const history = n.history.filter((x) => x.day <= graph.day);
  if (history.length > 1) {
    const box = elem("details");
    box.append(elem("summary", "已发布版本 · " + history.length));
    for (const old of history.reverse()) {
      const label =
        dayText(old.day) +
        (old.from > old.day ? " → " + dayText(old.from) + " 生效" : "");
      const entry = button("", () => seek(old.day), "kg-past");
      entry.append(elem("small", label), elem("span", format(old)));
      box.append(entry);
    }
    detail.append(box);
  }
  related(n.incoming, true);
  related(n.outgoing, false);
  if (
    n.incoming.some((e) => e.relation === "同期公开公告") ||
    n.outgoing.some((e) => e.relation === "同期公开公告")
  )
    detail.append(elem("div", "同期公告只表示时间重合。", "kg-hint"));
}

function match() {
  results.replaceChildren();
  results.hidden = !query.value.trim();
  if (results.hidden || !graph) return;
  for (const n of graph.search(query.value)) {
    const item = button("", () => select(n, true));
    item.append(elem("span", n.title), elem("small", dayText(n.first)));
    results.append(item);
  }
  if (!results.childElementCount)
    results.append(elem("span", "截至这一天没有匹配的知识"));
}

function searchPanel(show) {
  $("Search").hidden = !show;
  $("Find").setAttribute("aria-expanded", String(show));
  if (show) query.focus();
  else {
    query.value = "";
    results.hidden = true;
    results.replaceChildren();
  }
}
function closeSelection() {
  if (!selected) return;
  selected = null;
  trail.length = 0;
  sky.select(null);
  if (graph?.isComposed) sky.fit();
  inspect();
}
function expand(open) {
  $("Content").hidden = !open;
  $("Toggle").setAttribute("aria-expanded", String(open));
  if (!open) {
    pause();
    closeSelection();
    searchPanel(false);
  }
}
$("Launch").onclick = () => {
  if (document.body.classList.contains("closed"))
    document.getElementById("panel").click();
  expand(true);
  $("Toggle").focus();
};
$("Toggle").onclick = () => expand($("Content").hidden);
$("Back").onclick = () => {
  if (trail.length) select(trail.pop(), true, true);
};
$("Preview").onclick = () => openView(true);
$("Return").onclick = () => openView(false);
$("Close").onclick = closeSelection;
window.addEventListener("ioa:panelview", closeSelection);
$("Find").onclick = () => searchPanel($("Search").hidden);
document.addEventListener("pointerdown", (e) => {
  if (!$("Search").hidden && !e.target.closest("#kgSearch, #kgFind"))
    searchPanel(false);
});
dock.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  if (!$("Search").hidden) {
    searchPanel(false);
    $("Find").focus();
  } else if (selected) {
    closeSelection();
    $("Toggle").focus();
  } else return;
  e.stopPropagation();
  e.preventDefault();
});
$("Day").oninput = (e) => seek(e.target.valueAsNumber);
$("Follow").onclick = () => seek(currentDay(), true);
$("Prev").onclick = () => seek(graph.day - 1);
$("Next").onclick = () => seek(graph.day + 1);
$("Play").onclick = play;
$("Plus").onclick = () => sky.zoom(1.45);
$("Minus").onclick = () => sky.zoom(1 / 1.45);
$("Fit").onclick = () => sky.fit();
query.oninput = match;
query.onfocus = match;
query.onkeydown = (e) => {
  if (e.key === "Enter") results.querySelector("button")?.click();
  if (e.key === "ArrowDown") {
    e.preventDefault();
    results.querySelector("button")?.focus();
  }
};

// The first state response may arrive before this module finishes loading.
if (typeof state !== "undefined" && state)
  sync({
    mode: state.mode,
    experiment: state.experiment,
    graph: state.knowledge_graph,
  });
