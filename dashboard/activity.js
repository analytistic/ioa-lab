// A node may be running its own task alongside several external requests.
const phaseLabels = {
  rpm_wait: "排队中", infer: "推理中", tool: "工具", demo: "演示中",
  preparing: "准备中", finishing: "收尾中",
};
const toolLabels = {
  find_agent:"按 ID 查名片", add_contact:"添加联系人", remove_contact:"移除联系人",
  browse_posts:"浏览帖子", search_posts:"搜索帖子", publish_post:"发帖", follow:"关注", unfollow:"取消关注",
  comment:"评论", like:"点赞", unlike:"取消点赞", repost:"转发",
  python: "Python", shell: "Shell", web_search: "网页搜索", web_read: "读网页",
  kb_search: "查知识库", memory_search: "查记忆", list_tasks: "查任务",
  read: "读文件", note: "写笔记", clock: "算时间",
};

function phaseLabel(a) {
  if (a.phase === "tool") return "工具 · " + (toolLabels[a.tool] || a.tool);
  return phaseLabels[a.phase] || "处理中";
}

function activityLane(n, a) {
  if (a.slot < 0) return "外部等待" + (a.peer ? " · " + (by[a.peer]?.label || a.peer) : "");
  if (a.slot) return "外部 " + a.slot + (a.peer ? " · " + (by[a.peer]?.label || a.peer) : "");
  return n.role === "user" ? "用户对话" : n.role === "personal" ? "主人任务" : "自主研究";
}

function activityTitle(n, a) {
  return activityLane(n, a) + " · " + phaseLabel(a) + (a.model ? " · " + a.model : "") +
    (a.process_id ? " · Worker PID " + a.process_id : "") + " · #" + a.msg;
}

function waitingCount(n, externalOnly = false) {
  return (n.activity || []).filter(a => a.phase === "rpm_wait" && (!externalOnly || a.slot !== 0)).length;
}

function activitySummary(n) {
  if (n.paused) return "已暂停";
  const waiting = waitingCount(n);
  const processing = n.active - waiting;
  const parts = [
    processing > 0 && "处理中 " + processing,
    waiting && "排队 " + waiting,
    n.queue && "收件箱 " + n.queue,
  ].filter(Boolean);
  if (parts.length) return parts.join(" · ");
  return agendaDone(n) ? "清单已结束" : state.status === "idle" ? "未运行" : n.failed ? "待重试" : "空闲";
}

function renderNodeActivity(n, el) {
  const rows = n.activity || [];
  const local = n.role === "personal" || n.role === "user" || !!n.initiative;
  const slots = new Map(rows.filter(a => a.slot >= 0).map(a => [a.slot, a]));
  const waiting = rows.filter(a => a.slot < 0 && a.phase === "rpm_wait").length;
  const title = [n.label, n.ip, n.paused ? "已暂停" : "",
    n.process_id && "PID " + n.process_id,
    n.role !== "user" && "对外 " + n.remote_active + "/" + n.capacity,
    waiting && "外部排队 " + waiting + " 条，不占执行位",
    n.queue && "收件箱待处理 " + n.queue + " 条（含等待重试的消息）",
    n.failed && "有失败记录的未完成消息 " + n.failed + " 条",
    n.awaiting_owner && "待主人确认 " + n.awaiting_owner,
  ].filter(Boolean).join(" · ");
  const description = [title, ...rows.map(a => activityTitle(n, a))].join("\n");
  if (el.title !== description) {
    el.title = description;
    el.setAttribute("aria-description", description);
  }
  el.classList.toggle("hasMail", n.queue > 0);
  // A queue can exceed capacity. Keep it separate from occupied slots.
  const badge = el.querySelector(".waiting");
  badge.hidden = !waiting;
  if (waiting && badge.textContent !== String(waiting)) badge.textContent = waiting;
  // Slot zero belongs to the user, owner or independent project.
  // When shrinking capacity keep previously assigned slot numbers until they drain.
  const count = n.role === "user" ? 0 : Math.max(n.capacity, ...slots.keys());
  const strip = el.querySelector(".slots");
  // CSS wraps external slots in rows of five. Slot zero stays beside the grid.
  strip.classList.toggle("with-main", local && count > 0);
  strip.classList.toggle("dense", count > 15);
  const first = local ? 0 : 1;
  const length = Math.max(0, count - first + 1);
  while (strip.childElementCount > length) strip.lastElementChild.remove();
  while (strip.childElementCount < length) strip.append(document.createElement("i"));
  for (let i = first; i <= count; ++i) {
    const a = slots.get(i);
    const phase = a?.phase || (i > n.capacity ? "retired" : "idle");
    const hint = activityLane(n, a || {slot:i}) + " · " + (a ? phaseLabel(a) : "空位") +
      (waiting ? " · 外部排队 " + waiting : "") + (n.queue ? " · 收件箱 " + n.queue : "");
    const cell = strip.children[i - first];
    if (cell.dataset.phase !== phase) cell.dataset.phase = phase;
    if (cell.title !== hint) cell.title = hint;
  }
}

function activityDetails(n) {
  const recent = n.last_tool;
  const lanes = (n.activity || []).map(a =>
    `<div class="activityRow" data-msg="${a.msg}" title="${esc(activityTitle(n, a))}">
       <span>${esc(activityLane(n, a))}</span>
       <span data-phase="${a.phase}">${esc(phaseLabel(a))}</span>
       <time>${a.seconds}s</time>
     </div>`
  );
  if (n.queue) {
    lanes.unshift(`<div class="activityRow"><span>收件箱</span><span>待处理</span><time>${n.queue} 条</time></div>`);
  }
  if (recent) {
    const stamp = new Date(recent.at * 1000).toTimeString().slice(0, 8);
    lanes.push(`<div class="activityRow recentTool" title="消息 #${recent.msg}">
      <span>上次工具</span><span>${esc(toolLabels[recent.tool] || recent.tool)}</span><time>${stamp}</time></div>`);
  }
  return lanes.length ? `<section id="activity" aria-label="当前工作状态">${lanes.join("")}</section>` : "";
}
