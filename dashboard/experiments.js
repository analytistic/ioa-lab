// All browser tabs share the same active backend. Bind each action to the
// experiment the operator saw when clicking, even while a poll is in flight.
function viewID(snapshot) {
  return snapshot.experiment || "fixture";
}
const picker = $("experimentPicker"), menu = $("experimentMenu"), mode = $("mode");
const deletion = $("deleteDialog");
let pickerSignature = "", deleting, managing = false;

function closePicker(focus = false) {
  menu.hidden = true;
  mode.setAttribute("aria-expanded", "false");
  if (focus) mode.focus();
}
function showPicker() {
  menu.hidden = false;
  mode.setAttribute("aria-expanded", "true");
  const current = menu.querySelector('[aria-current="true"]');
  current?.scrollIntoView({ block: "nearest" });
}
function visitStudy(port, demo = false) {
  closePicker(true);
  const url = new URL(location.href);
  if (port) url.searchParams.set("api", String(port));
  if (demo) url.searchParams.set("demo", "1");
  else url.searchParams.delete("demo");
  if (url.href !== location.href) location.assign(url);
}
function drawPicker() {
  // Paired runs each have a live controller. Switch this browser tab's API
  // endpoint, leaving the running experiments and other tabs untouched.
  const pair = state.pair;
  const views = state.study_views;
  const pinned = !!(views || pair);
  const runs = views ? state.experiments.filter(r => views[r.id]) :
    pair ? state.experiments.filter(r => r.id === state.experiment || r.id === pair.other) : state.experiments;
  const locked = state.status !== "idle";
  mode.disabled = managing;
  const signature = JSON.stringify([state.experiment, state.status, views, pair?.status, runs, managing]);
  if (signature === pickerSignature) return;
  pickerSignature = signature;
  const id = state.experiment;
  $("modeName").textContent = pair ? (pair.arm === "ioa" ? "IoA 组" : "单助手组") :
    id ? "模型实验" : "本地演示";
  $("modeId").textContent = id || "";
  $("modeId").hidden = !id;
  $("demoChoice").setAttribute("aria-current", String(!id));
  $("demoChoice").hidden = !!pair && !views;
  $("demoChoice").disabled = managing || (!views && locked);
  $("createExperiment").hidden = pinned;
  $("createExperiment").disabled = locked || managing;
  $("pickerHint").hidden = !locked && !pinned;
  $("pickerHint").textContent = pinned ? "仅切换查看，不影响其他组运行" : "结束运行后可以切换、新建或删除实验";
  $("experimentCount").textContent = runs.length;
  const list = $("experimentList");
  const scroll = list.scrollTop;
  list.replaceChildren();
  for (const run of runs) {
    const row = document.createElement("div");
    const selected = run.id === id;
    row.className = "experimentRow";
    const pick = document.createElement("button");
    pick.className = "pickExperiment";
    pick.setAttribute("aria-current", String(selected));
    pick.setAttribute("aria-label", "选择实验 " + run.id);
    const created = new Date(run.created * 1000);
    const pad = n => String(n).padStart(2, "0");
    const date = [created.getFullYear(), pad(created.getMonth() + 1), pad(created.getDate())].join(".");
    const stamp = date + " " + pad(created.getHours()) + ":" + pad(created.getMinutes());
    pick.innerHTML = '<span class="pickMark">' + icon("check", 15) + "</span>" +
      '<span class="runLabel">' + esc(run.id) + '<small>创建于 ' + stamp + '</small></span>';
    if (pinned) {
      const target = views?.[run.id];
      const connected = target ? target.arm === "ioa" : (pair.arm === "ioa") === selected;
      const status = target?.status ?? (selected ? state.status : pair.status);
      pick.querySelector("small").textContent = (connected ? "IoA 组" : "单助手组") +
        " · " + ({ idle: "未运行", stopping: "正在结束", running: "运行中", completed: "已完成" }[status] || status);
      pick.onclick = () => {
        if (selected) closePicker(true);
        else visitStudy(target?.port ?? pair.port);
      };
      row.append(pick);
      list.append(row);
      continue;
    }
    pick.onclick = () => chooseExperiment({ op: "select", id: run.id });
    const remove = document.createElement("button");
    remove.className = "removeExperiment";
    remove.title = "删除实验 " + run.id;
    remove.setAttribute("aria-label", remove.title);
    remove.innerHTML = icon("trash", 15);
    remove.onclick = () => {
      closePicker();
      deleting = { op: "delete", id: run.id, confirm: run.id, view: viewID(state) };
      $("deleteId").textContent = run.id;
      deletion.showModal();
      $("cancelDelete").focus();
    };
    pick.disabled = remove.disabled = locked || managing;
    row.append(pick, remove);
    list.append(row);
  }
  if (!runs.length) list.innerHTML = '<p class="emptyList">还没有模型实验</p>';
  list.scrollTop = scroll;
}

async function chooseExperiment(action) {
  if (managing || state.status !== "idle") return;
  closePicker(true);
  if ((action.op === "mode" && state.mode === "fixture") ||
      (action.op === "select" && state.experiment === action.id)) return;
  managing = true;
  render();
  try {
    const result = await update(action);
    if (result && action.op === "create") toast("已新建 " + result.experiment + "，等待开始");
    if (result && action.op === "delete") toast("已删除 " + action.id);
  } finally {
    managing = false;
    render();
    mode.focus();
  }
}

$("demoChoice").onclick = () => state.study_views
  ? visitStudy(null, true) : chooseExperiment({ op: "mode", mode: "fixture" });
$("createExperiment").onclick = () => chooseExperiment({ op: "create" });
$("cancelDelete").onclick = () => deletion.close();
$("confirmDelete").onclick = () => {
  const action = deleting;
  deletion.close();
  if (action) chooseExperiment(action);
};
deletion.onclose = () => { deleting = null; mode.focus(); };
mode.onclick = () => menu.hidden ? showPicker() : closePicker();
picker.addEventListener("keydown", e => {
  if (e.key === "Escape" && !menu.hidden) {
    e.stopPropagation();
    closePicker(true);
  }
  if (["ArrowDown", "ArrowUp"].includes(e.key)) {
    e.preventDefault();
    if (menu.hidden) showPicker();
    const choices = [...menu.querySelectorAll("button:not(:disabled):not([hidden])")];
    if (!choices.length) return;
    const i = choices.indexOf(document.activeElement);
    const next = e.key === "ArrowDown" ? i + 1 : (i < 0 ? -1 : i - 1);
    choices.at(next % choices.length)?.focus();
  }
});
document.addEventListener("pointerdown", e => {
  if (!picker.contains(e.target)) closePicker();
});
document.addEventListener("focusin", e => {
  if (!picker.contains(e.target)) closePicker();
});
