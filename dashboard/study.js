// The monitor observes network activity; it never runs a probe or reads answers.
const studyBar = document.getElementById("studyBar");
const studyFields = [...studyBar.querySelectorAll("[data-metric]")];
const studyNumbers = new Intl.NumberFormat("zh-CN");

function renderStudy(metrics) {
  studyBar.hidden = !metrics;
  if (!metrics) {
    studyBar.open = false;
    return;
  }
  drawStudyAccuracy(metrics.accuracy);
  const values = { ...metrics, messages: metrics.requests + metrics.replies };
  for (const field of studyFields) {
    const text = studyNumbers.format(values[field.dataset.metric]);
    if (field.textContent !== text) field.textContent = text;
  }
}
document.addEventListener("pointerdown", event => {
  if (!studyBar.contains(event.target)) studyBar.open = false;
});
studyBar.addEventListener("keydown", event => {
  if (event.key === "Escape" && studyBar.open) {
    event.stopPropagation();
    studyBar.open = false;
    studyBar.querySelector("summary").focus();
  }
});

// A point represents one scheduled period, including all users sharing a ticket.
const studyPlot = document.getElementById("studyPlot");
const studySample = document.getElementById("studySample");
let studySeriesKey;

function drawStudyAccuracy(scores) {
  const key = JSON.stringify(scores || null);
  if (key === studySeriesKey) return;
  studySeriesKey = key;
  const percent = row => row?.scored ? (100 * row.correct / row.scored).toFixed(1) + "%" : "—";
  const counts = row => studyNumbers.format(row.correct) + " / " + studyNumbers.format(row.scored);
  document.getElementById("studyRate").textContent = percent(scores);
  document.getElementById("studyScore").textContent = scores
    ? "正确 / 已评　" + counts(scores) : "未接入评分";
  studyPlot.replaceChildren();
  const periods = scores?.periods || [];
  const svg = (tag, attrs, text, parent = studyPlot) => {
    const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [name, value] of Object.entries(attrs)) node.setAttribute(name, value);
    if (text != null) node.textContent = text;
    parent.append(node);
    return node;
  };
  const label = (x, y, text) => svg("text", { x, y, "text-anchor": "middle" }, text);
  const y = ratio => 80 - 70 * ratio;
  const width = 256 / Math.max(periods.length, 1);
  const x = i => 36 + (i + 0.5) * width;
  for (const ratio of [0, .5, 1]) {
    const pos = y(ratio);
    svg("line", { class: "axis", x1: 36, x2: 292, y1: pos, y2: pos });
    svg("text", { x: 30, y: pos + 3, "text-anchor": "end" }, ratio * 100 + "%");
  }
  let line = "", connected = false;
  periods.forEach((p, i) => {
    if (p.scored) line += (connected ? "L" : "M") + x(i) + " " + y(p.correct / p.scored);
    connected = !!p.scored;
  });
  if (line) svg("path", { class: "trend", d: line });
  else label(164, 37, scores ? "暂无已评分任务" : "未找到匹配的评分库");
  const describe = p => "第 " + p.step + " 期 · " + (p.scored
    ? percent(p) + "　正确 / 已评 " + counts(p) + (p.unfiled ? "　未提交 " + p.unfiled : "")
    : "暂无评分");
  const latest = periods.filter(p => p.scored).at(-1);
  const reset = () => {
    studySample.textContent = latest ? describe(latest) : periods.length ? "任务期次" : "";
  };
  reset();
  periods.forEach((p, i) => {
    if (periods.length <= 12 || !i || p.step % 5 === 0) label(x(i), 97, p.step);
    const group = svg("g", { tabindex: 0, role: "img", "aria-label": describe(p) });
    if (p.scored) svg("circle", { cx: x(i), cy: y(p.correct / p.scored), r: 3.3 }, null, group);
    svg("rect", { x: x(i) - width / 2, y: 4, width, height: 97, rx: 3 }, null, group);
    group.onpointerenter = group.onfocus = () => { studySample.textContent = describe(p); };
    group.onpointerleave = group.onblur = reset;
  });
}
