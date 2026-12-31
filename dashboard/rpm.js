// The server owns the limit. Keep a local preview only while editing.
const ratePane = $("rpmPane"), rateWheel = $("rpmWheel"), rateRange = $("rpmRange");
let rateEdit = null, rateTimer, rateDrag, rateView;

function showRateLimit(value) {
  const { min, max, step } = state.rpm;
  const percent = 100 * (value - min) / (max - min);
  rateRange.min = min;
  rateRange.max = max;
  rateRange.step = step;
  rateRange.value = value;
  rateRange.style.setProperty("--fill", percent + "%");
  rateWheel.setAttribute("aria-valuemin", min);
  rateWheel.setAttribute("aria-valuemax", max);
  rateWheel.setAttribute("aria-valuenow", value);
  rateWheel.setAttribute("aria-valuetext", "每分钟最多 " + value + " 次请求");
  $("rpmTarget").textContent = value;
  $("rpmArc").setAttribute("stroke-dasharray", percent + " 100");
  $("rpmDot").setAttribute("transform", "rotate(" + (percent * 2.7) + " 40 40)");
  $("rpmDec").disabled = value === min;
  $("rpmInc").disabled = value === max;
  $("rpmSync").textContent = rateEdit ? "调整中" : (60 / value).toFixed(2) + " 秒/次";
}

function drawRate() {
  if ($("profilesDialog").open && typeof updatePool === "function") updatePool();
  if (rateView !== state.experiment) {
    clearTimeout(rateTimer);
    rateEdit = rateDrag = null;
    rateView = state.experiment;
  }
  $("rateDock").hidden = !state.rpm;
  drawTimeline();
  if (!state.rpm) return;
  ratePane.inert = managing;
  const { limit, actual, waiting } = state.rpm;
  $("rpmActual").textContent = actual;
  $("rpmWaiting").textContent = waiting;
  $("rpmWaiting").classList.toggle("hasWait", waiting > 0);
  showRateLimit(rateEdit?.value ?? limit);
  if (!rateEdit && state.rpm.cooldown_sec > 0) $("rpmSync").textContent = "冷却 " + Math.ceil(state.rpm.cooldown_sec) + " 秒";
}

function showRateOffline() {
  clearTimeout(rateTimer);
  rateEdit = rateDrag = null;
  ratePane.inert = true;
  $("rpmActual").textContent = "—";
  $("rpmWaiting").textContent = "—";
  $("rpmSync").textContent = "未连接";
}

async function flushRate() {
  clearTimeout(rateTimer);
  const edit = rateEdit;
  if (!edit || edit.sent || edit.view !== state.experiment) return;
  edit.sent = true;
  const response = await update({op: "rpm", value: edit.value, view: edit.view});
  if (edit !== rateEdit) return;
  rateEdit = null;
  drawRate();
  if (!response) toast("限速未更新，已恢复到上次确认值");
}

function editRate(next, immediate = false) {
  if (!state?.rpm || managing || ratePane.inert) return;
  const { min, max, step } = state.rpm;
  const value = Math.max(min, Math.min(max, Math.round(next / step) * step));
  if (value === (rateEdit?.value ?? state.rpm.limit)) return;
  rateEdit = { value, view: state.experiment };
  showRateLimit(value);
  clearTimeout(rateTimer);
  if (immediate) flushRate();
  else rateTimer = setTimeout(flushRate, 160);
}

function rateStep(direction) {
  editRate(Number(rateRange.value) + direction * state.rpm.step, true);
}
$("rpmDec").onclick = () => rateStep(-1);
$("rpmInc").onclick = () => rateStep(1);
rateRange.oninput = () => editRate(Number(rateRange.value));
rateRange.onchange = flushRate;
ratePane.addEventListener("wheel", e => {
  if (!e.deltaY || e.ctrlKey) return;
  e.preventDefault();
  editRate(Number(rateRange.value) - Math.sign(e.deltaY) * state.rpm.step);
}, {passive:false});
rateWheel.onkeydown = e => {
  const { min, max, step } = state.rpm, current = Number(rateRange.value);
  const keys = { ArrowRight:current + step, ArrowUp:current + step,
    ArrowLeft:current - step, ArrowDown:current - step, Home:min, End:max };
  if (!Object.hasOwn(keys, e.key)) return;
  e.preventDefault();
  editRate(keys[e.key]);
};
rateWheel.onpointerdown = e => {
  if (e.button !== 0) return;
  rateWheel.setPointerCapture(e.pointerId);
  rateDrag = { x:e.clientX, y:e.clientY, value:Number(rateRange.value), pointer:e.pointerId };
};
rateWheel.onpointermove = e => {
  if (rateDrag?.pointer !== e.pointerId) return;
  const steps = Math.round((e.clientX - rateDrag.x + rateDrag.y - e.clientY) / 5);
  editRate(rateDrag.value + steps * state.rpm.step);
};
rateWheel.onlostpointercapture = () => { rateDrag = null; flushRate(); };
