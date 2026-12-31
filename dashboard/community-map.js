// The board is shared infrastructure. It never receives an agent ID or a queue.
const communityHub = $("communityHub");
let hubPosition, clearHubStatus;
communityHub.onclick = () => openView("community");

function positionCommunity(x, y, roomForStatus) {
  communityHub.hidden = state.social == null;
  if (communityHub.hidden) return;
  hubPosition = {x,y};
  communityHub.style.left = x+"px";
  communityHub.style.top = y+"px";
  communityHub.classList.toggle("compact", !roomForStatus);
}

function drawCommunityLinks() {
  const paths = new Map();
  if (communityHub.hidden) return $("communityLinks").replaceChildren();
  const involved = new Set((state.social_map?.recent || []).map(a => a.actor));
  for (const n of state.nodes) {
    if (n.role === "user" || !coords[n.id]) continue;
    const point = coords[n.id];
    const d = `M${point.x} ${point.y} L${hubPosition.x} ${hubPosition.y}`;
    const style = [involved.has(n.id) && "recent", n.initiative && "creator"].filter(Boolean).join(" ");
    paths.set(n.id, {d, style});
  }
  syncPaths($("communityLinks"), "data-actor", paths);
}

function animateCommunity(action) {
  const agent = coords[action.actor];
  const [from,to] = action.returned ? [hubPosition,agent] : [agent,hubPosition];
  const path = `M${from.x} ${from.y} L${to.x} ${to.y}`;
  const pulse = document.createElementNS("http://www.w3.org/2000/svg","g");
  pulse.classList.add("communityPulse");
  pulse.dataset.actor = action.actor;
  pulse.dataset.direction = action.returned ? "from-board" : "to-board";
  pulse.innerHTML = `<path d="${path}" fill="none" stroke="currentColor" stroke-width="1.5" stroke-dasharray="4 4"/>
    <g fill="currentColor"><circle r="8" opacity=".2"/><circle r="4"/><circle r="1.6" fill="white"/>
    <animateMotion begin="indefinite" dur="1.05s" path="${path}" fill="freeze"/></g>`;
  $("flights").append(pulse);
  pulse.querySelector("animateMotion").beginElement();
  setTimeout(()=>pulse.remove(),1100);
}

function updateCommunityMap(previous) {
  const map = state.social_map;
  clearTimeout(clearHubStatus);
  $("hubActivity").textContent = "";
  communityHub.classList.remove("engaged");
  if (communityHub.hidden) return;
  $("hubCount").textContent = map ? (map.posts + (map.official || 0))+" 帖" : "";
  const recent = (map?.recent || []).filter(a=>coords[a.actor] && by[a.actor]?.role!=="user");
  const describe = a => displayName(a.actor)+" · "+toolLabels[a.tool];
  communityHub.title = [`社区 · 原创 ${map?.posts || 0} · 官网 ${map?.official || 0}`, ...recent.slice(0,4).map(describe)].join("\n");
  drawCommunityLinks();
  // Initial load, switching experiments and replays must not animate historical actions.
  if (previous == null || document.hidden) return;
  const fresh = recent.filter(a=>a.id>previous);
  if (!fresh.length) return;
  const active = new Set(fresh.map(a=>a.actor));
  const headline = fresh.find(a=>["publish_post","comment","repost"].includes(a.tool)) || fresh[0];
  $("hubActivity").textContent = describe(headline)+(active.size>1 ? "  +"+(active.size-1) : "");
  communityHub.classList.add("engaged");
  clearHubStatus = setTimeout(()=>{
    communityHub.classList.remove("engaged");
    $("hubActivity").textContent = "";
  },2000);
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  // A single turn can browse, follow and like in the same polling interval.
  const seen = new Set();
  for (const action of fresh) {
    const key = action.actor + "/" + action.returned;
    if (seen.has(key)) continue;
    seen.add(key);
    animateCommunity(action);
  }
}
