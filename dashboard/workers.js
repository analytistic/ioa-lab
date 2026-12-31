// The run remains under backend control when this dialog or the tab closes.
const renderWorkers = (() => {
  const dialog = $("workersDialog"), count = $("workersInput"), limit = $("concurrencyInput");
  const percent = v => v == null ? "—" : v.toFixed(1) + "%";
  const memory = v => v == null ? "—" : v >= 2 ** 30
    ? (v / 2 ** 30).toFixed(1) + " GiB" : Math.round(v / 2 ** 20) + " MiB";
  const duration = v => v == null ? "—" : v.toFixed(v < 1 ? 2 : 1) + " 秒";
  const status = {rpm:"等 RPM",worker:"等 Worker",node:"等节点空位",model:"等推理空位",
    sandbox:"等沙盒空位",ready:"待调度",paused:"已暂停"};
  let dirty = false, saving = false, failure = "";

  function controls() {
    const c = state.worker_config, rows = state.ray_workers;
    if (!c) return;
    if (!dirty) {
      count.value = c.workers;
      limit.value = c.concurrency;
    }
    const same = +count.value === c.workers && +limit.value === c.concurrency;
    const busy = state.status === "stopping" || (state.status === "running" && !rows.length);
    const total = Math.min(c.max_concurrency, +count.value * +limit.value);
    const valid = count.validity.valid && limit.validity.valid;
    $("workerSave").disabled = saving || busy || !valid || (same && !c.error);
    $("workerSave").textContent = saving ? "提交中" : c.error && same ? "重试" : "应用";
    $("workerHint").textContent = valid
      ? "最多同时执行 " + total + " 个调用 · 全局上限为 " + c.model_limit + " 路推理、" + c.sandbox_limit + " 路沙盒"
      : "Worker 数量为 1–" + c.max_workers + "，每个 Worker 的并发上限为 1–" + c.max_concurrency;
    const note = $("workerNote");
    note.classList.toggle("workerError", !!(failure || c.error));
    note.textContent = failure || (c.error ? "进程调整未完成，请重试或减小数量。" :
      busy ? "实验正在启动或结束，请稍候。" :
      state.status === "idle" ? "配置保存在当前实验，启动时生效。" :
      c.resizing ? "正在调整进程，已开始的调用继续执行。" :
      "应用后立即调整新请求，已开始的调用会正常完成。");
  }

  function render() {
    const c = state.worker_config, rows = state.ray_workers || [], r = state.resources;
    $("workersButton").hidden = !c;
    if (!c) return;
    const active = rows.reduce((n,w) => n+w.active,0);
    const tools = rows.reduce((n,w) => n+w.sandbox,0);
    $("workersButton").title = "资源监控与 Worker 配置 · " + rows.length + " 个进程 · " + active + " 个调用";
    if (!dialog.open) return;
    $("workerExperiment").textContent = state.experiment;
    $("hostStats").innerHTML = [
      ["本机 CPU", percent(r?.cpu)],
      ["本机内存", percent(r?.memory), "可用 " + memory(r?.available)],
      ["主进程 CPU", percent(r?.driver?.cpu), "内存 " + memory(r?.driver?.rss)],
    ].map(([title, value, sub]) => `<div>${title}<strong>${value}</strong>${sub ? "<small>"+sub+"</small>" : ""}</div>`).join("");
    $("workerCount").textContent = rows.length + " / " + c.workers;
    $("workerUse").innerHTML = `<i></i>推理 ${active-tools}<i></i>沙盒 ${tools}`;
    $("workerRows").innerHTML = rows.map((w,i) => {
      const info = r?.workers?.[w.pid];
      const draining = w.draining || w.active > c.concurrency;
      const unit = 100 / Math.max(w.active,c.concurrency);
      return `<tr><td>#${String(i+1).padStart(2,"0")}<small>PID ${w.pid}</small></td>
        <td><div class="workerLoad"><span class="workerBar"><i style="width:${unit*(w.active-w.sandbox)}%"></i><i style="width:${unit*w.sandbox}%"></i></span>
        <span>${draining ? "收尾 " + w.active : w.active+" / "+c.concurrency}</span></div></td>
        <td>${percent(info?.cpu)}</td><td>${memory(info?.rss)}</td></tr>`;
    }).join("") || '<tr><td colspan="4">' + (state.status === "idle" ? "实验启动后显示进程" : "正在准备执行进程") + '</td></tr>';
    const q = c.queue;
    const reasons = Object.entries(status).filter(([k]) => q.blocked[k])
      .map(([k, label]) => label + " " + q.blocked[k]).join(" · ");
    $("workerQueue").innerHTML = `<div>当前排队 <b>${q.waiting}</b><span>${reasons}</span></div>
      <div title="近 60 秒内获准执行的 ${q.samples} 次模型请求">近 60 秒等待<span>中位数 <b>${duration(q.median)}</b>　P95 <b>${duration(q.p95)}</b></span></div>`;
    controls();
  }

  $("workersButton").onclick = () => {
    failure = "";
    dirty = false;
    count.max = state.worker_config.max_workers;
    limit.max = state.worker_config.max_concurrency;
    dialog.showModal();
    render();
  };
  $("workersClose").onclick = () => dialog.close();
  $("workerForm").oninput = () => {
    dirty = true;
    failure = "";
    controls();
  };
  $("workerForm").onsubmit = async e => {
    e.preventDefault();
    if ($("workerSave").disabled) return;
    const view = viewID(state);
    saving = true;
    failure = "";
    count.disabled = limit.disabled = true;
    controls();
    const result = await update({op:"workers", view, workers:+count.value, concurrency:+limit.value},
      error => { failure = error; });
    if (result && viewID(result) === view) dirty = false;
    saving = false;
    count.disabled = limit.disabled = false;
    render();
  };
  return render;
})();
