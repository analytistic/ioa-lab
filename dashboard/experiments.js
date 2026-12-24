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
function drawPicker() {
  const runs = state.experiments;
  const locked = state.status !== "idle";
  const signature = JSON.stringify([state.experiment, locked, runs, managing]);
  if (signature === pickerSignature) return;
  pickerSignature = signature;
  mode.disabled = managing;
  const id = state.experiment;
  $("modeName").textContent = id ? "模型实验" : "本地演示";
  $("modeId").textContent = id || "";
  $("modeId").hidden = !id;
  $("demoChoice").setAttribute("aria-current", String(!id));
  $("demoChoice").disabled = $("createExperiment").disabled = locked || managing;
  $("pickerHint").hidden = !locked;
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

$("demoChoice").onclick = () => chooseExperiment({ op: "mode", mode: "fixture" });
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
    const choices = [...menu.querySelectorAll("button:not(:disabled)")];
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
