// A node may be running its own task alongside several external requests.
const phaseLabels = {
  rpm_wait: "等 RPM", infer: "推理中", tool: "工具", demo: "演示中",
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
  if (a.slot) return "外部 " + a.slot + (a.peer ? " · " + (by[a.peer]?.label || a.peer) : "");
  return n.role === "user" ? "用户对话" : n.role === "personal" ? "主人任务" : "自主研究";
}

function activityTitle(n, a) {
  return activityLane(n, a) + " · " + phaseLabel(a) + (a.model ? " · " + a.model : "") + " · " + a.seconds + " 秒 · #" + a.msg;
}

function renderNodeActivity(n, el) {
  const rows = n.activity || [];
  const local = n.role === "personal" || n.role === "user" || !!n.initiative;
  const slots = new Map(rows.map(a => [a.slot, a]));
  const title = [n.label, n.ip, n.paused ? "已暂停" : "",
    n.role !== "user" && "对外 " + n.remote_active + "/" + n.capacity,
    n.queue && "排队 " + n.queue,
    n.awaiting_owner && "待主人确认 " + n.awaiting_owner,
  ].filter(Boolean).join(" · ");
  el.title = [title, ...rows.map(a => activityTitle(n, a))].join("\n");
  el.setAttribute("aria-label", n.label);
  el.setAttribute("aria-description", el.title);
  // Slot zero belongs to the user, owner or independent project.
  // When shrinking capacity keep previously assigned slot numbers until they drain.
  const count = n.role === "user" ? 0 : Math.max(n.capacity, ...slots.keys());
  const strip = el.querySelector(".slots");
  strip.classList.toggle("dense", count > 12);
  let html = "";
  for (let i = local ? 0 : 1; i <= count; ++i) {
    const a = slots.get(i);
    const phase = a?.phase || "idle";
    const hint = activityLane(n, a || {slot:i}) + " · " + (a ? phaseLabel(a) : "空闲");
    html += `<i data-phase="${phase}" title="${esc(hint)}"></i>`;
  }
  if (strip.innerHTML !== html) strip.innerHTML = html;
}

function activityDetails(n) {
  const recent = n.last_tool;
  const lanes = (n.activity || []).map(a =>
    `<div class="activityRow" title="${esc(activityTitle(n, a))}">
       <span>${esc(activityLane(n, a))}</span>
       <span data-phase="${a.phase}">${esc(phaseLabel(a))}</span>
       <time>${a.seconds}s</time>
     </div>`
  );
  if (recent) {
    const stamp = new Date(recent.at * 1000).toTimeString().slice(0, 8);
    lanes.push(`<div class="activityRow recentTool" title="消息 #${recent.msg}">
      <span>上次工具</span><span>${esc(toolLabels[recent.tool] || recent.tool)}</span><time>${stamp}</time></div>`);
  }
  return lanes.length ? `<section id="activity" aria-label="当前工作状态">${lanes.join("")}</section>` : "";
}
