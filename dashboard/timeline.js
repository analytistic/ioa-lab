// Plot provider responses on the server's clock, independent of browser clock skew.
const ratePlot = $("ratePlot"), rateTip = $("rateTip");
let timelineKey, marks = [], selectedMark = null;
function rateTime(ts, seconds = false) {
  return new Date(ts * 1000).toTimeString().slice(0, seconds ? 8 : 5);
}
function clearRateTip() {
  rateTip.hidden = true;
  selectedMark = null;
}
function showRateTip(mark) {
  if (!mark) return clearRateTip();
  selectedMark = mark.key;
  const { event, count, x, y } = mark;
  let text = rateTime(event.ts, true);
  if (count) {
    const actor = by[event.actor]?.label || event.actor;
    text += " · " + actor + " · 消息 #" + event.msg;
    text += "\n累计 " + count + " 次 · " + event.rpm + " RPM";
    if (event.retry_after != null) text += " · 服务要求 " + Math.ceil(event.retry_after) + " 秒";
    if (event.delay != null) text += " · 重试等待 " + Number(event.delay.toFixed(1)) + " 秒";
  } else {
    text += " · 调至 " + event.rpm + " RPM";
  }
  if (rateTip.textContent !== text) rateTip.textContent = text;
  rateTip.hidden = false;
  rateTip.style.left = Math.max(0, Math.min(x - rateTip.offsetWidth / 2, ratePlot.clientWidth - rateTip.offsetWidth)) + "px";
  rateTip.style.top = (y - rateTip.offsetHeight - 8) + "px";
}

function drawTimeline() {
  const data = state?.rpm;
  if (!data) {
    timelineKey = null;
    marks = [];
    clearRateTip();
    return;
  }
  const { now, window_sec: span, points_429: points, rpm_changes: changes, total_429_30m: total } = data;
  const w = ratePlot.clientWidth, h = ratePlot.clientHeight;
  const key = [state.experiment, Math.floor(now), w, h, total, points.at(-1)?.ts,
    points.at(-1)?.delay, changes.length, changes.at(-1)?.ts].join("/");
  if (timelineKey === key || !w || !h) return;
  if (timelineKey?.split("/")[0] !== state.experiment) clearRateTip();
  timelineKey = key;
  $("rateCount").textContent = "累计 " + total + " 次";
  $("rateCount").classList.toggle("throttled", total > 0);
  const left = 15 + String(total).length * 6, right = w - 6, top = 10, base = h - 19;
  const t0 = now - span, ticks = w < 400 ? 3 : 6;
  const xOf = ts => left + Math.round((ts - t0) * (right - left) / span);
  const yOf = count => base - Math.round(count * (base - top) / Math.max(total, 1));
  const grid = "color-mix(in srgb, var(--muted) 19%, transparent)";
  const svg = $("rateSvg");
  svg.setAttribute("viewBox", "0 0 " + w + " " + h);
  let html = `<defs><linearGradient id="limitFill" x1="0" x2="0" y1="0" y2="1">
    <stop stop-color="var(--error-tone)" stop-opacity=".23"/>
    <stop offset="1" stop-color="var(--error-tone)" stop-opacity=".02"/>
  </linearGradient></defs>`;
  for (const value of total >= 2 && h >= 75 ? [0, Math.round(total/2), total] : [0, Math.max(total, 1)]) {
    const y = yOf(value);
    html += `<path stroke="${grid}" d="M${left} ${y} H${right}"/>
      <text x="${left-7}" y="${y+3}" text-anchor="end">${value}</text>`;
  }
  for (let i=0; i<=ticks; i++) {
    const ts = t0 + i * span / ticks, x = xOf(ts);
    const anchor = i === 0 ? "start" : i === ticks ? "end" : "middle";
    html += `<path stroke="${grid}" stroke-dasharray="2 3" d="M${x} ${top} V${base}"/>
      <text x="${x}" y="${h-3}" text-anchor="${anchor}">${i === ticks ? "现在" : rateTime(ts)}</text>`;
  }
  marks = [];
  let lastLabel = -Infinity, priorErrors = 0;
  for (const event of changes) {
    const x = xOf(event.ts);
    marks.push({key:"r"+event.ts, x, y:top, event});
    html += `<path class="rateLine" stroke="var(--public-tone)" stroke-opacity=".7" stroke-dasharray="3 3" d="M${x} ${top} V${base}"/>`;
    if (x - lastLabel > 46 && x < right - 25) {
      while (priorErrors < total && points[priorErrors].ts <= event.ts) priorErrors++;
      const labelY = total && priorErrors * 2 >= total ? base - 7 : top + 9;
      html += `<text class="rateChange" x="${x+3}" y="${labelY}">${event.rpm}</text>`;
      lastLabel = x;
    }
  }
  if (!total) {
    html += `<path d="M${left} ${base}H${right}" stroke="var(--individual-tone)" stroke-opacity=".72" stroke-width="1.5"/>
      <text class="rateEmpty" x="${(left+right)/2}" y="${(base+top)/2+4}" text-anchor="middle">近 30 分钟未触发 429</text>`;
  } else {
    let path = "M" + left + " " + base, dots = "";
    points.forEach((event,i) => {
      const count = i+1, x = xOf(event.ts), y = yOf(count);
      marks.push({ key:"e"+event.ts+"-"+event.msg, x, y, count, event });
      // Dense bursts share the same pixel. Retain each event for keyboard inspection.
      if (points[count] && xOf(points[count].ts) === x) return;
      path += "H" + x + "V" + y;
      dots += `<circle cx="${x}" cy="${y}" r="3.2"/><circle cx="${x}" cy="${base}" r="2.8"/>`;
    });
    path += "H" + right;
    html += `<path fill="url(#limitFill)" d="${path}V${base}Z"/>
      <path fill="none" stroke="var(--error-tone)" stroke-width="1.6" d="${path}"/>
      <g fill="var(--error-tone)" stroke="var(--rail)" stroke-width="1">${dots}</g>`;
  }
  svg.innerHTML = html;
  marks.sort((a,b)=>a.event.ts-b.event.ts);
  if (selectedMark) showRateTip(marks.find(mark => mark.key === selectedMark));
}

function inspectRate(e) {
  const bounds = ratePlot.getBoundingClientRect();
  const x = e.clientX - bounds.left, y = e.clientY - bounds.top;
  let closest, distance = e.pointerType === "touch" ? 20 : 10;
  for (const mark of marks) {
    const dy = mark.count ? Math.min(Math.abs(y - mark.y), Math.abs(y - bounds.height + 19)) : 0;
    const d = Math.hypot(mark.x - x, dy);
    if (d <= distance) { closest=mark; distance=d; }
  }
  showRateTip(closest);
}
ratePlot.onpointerdown = ratePlot.onpointermove = inspectRate;
ratePlot.onpointerleave = e => { if (e.pointerType !== "touch") clearRateTip(); };
ratePlot.onblur = clearRateTip;
ratePlot.onkeydown = e => {
  if (e.key === "Escape") { clearRateTip(); e.stopPropagation(); return; }
  if (!marks.length || !["ArrowLeft","ArrowRight"].includes(e.key)) return;
  e.preventDefault();
  const i = marks.findIndex(mark => mark.key === selectedMark);
  const next = e.key === "ArrowRight" ? i + 1 : (i === -1 ? marks.length - 1 : i - 1);
  showRateTip(marks[(next + marks.length) % marks.length]);
};
new ResizeObserver(drawTimeline).observe(ratePlot);
