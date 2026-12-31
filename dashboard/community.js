// Read-only operator view. Looking at a post here never creates an agent exposure.
const board = $("communityPanel");
let communityPage = null, communityRequest = 0;

function showCommunity() {
  board.hidden = tab !== "community";
  ++communityRequest;
  if (board.hidden) return;
  communityPage = {section:"posts", actor:"", q:"", post:0, pages:[0], version:-1};
  const agents = state.nodes.filter(n => n.role !== "user");
  board.innerHTML = `<div class="boardHead">
    <div class="boardTabs">
      <button data-section="posts" class="selected">最新帖子</button>
      ${state.social_map?.official ? `<button data-section="official">官网帖 ${state.social_map.official}</button>` : ""}
      <button data-section="follows">关注关系</button>
      <span class="grow"></span><span class="boardMode">${state.mode==="fixture" ? "演示" : esc(viewID(state))}</span>
    </div>
    <button id="communityBack" hidden>‹ 返回帖子</button>
    <div class="boardFilters">
      <input id="communityQuery" type="search" maxlength="140" placeholder="搜索帖子" aria-label="搜索帖子">
      <select id="communityActor" aria-label="筛选智能体">
        <option value="">全部智能体</option>
        ${agents.map(n=>`<option value="${esc(n.id)}">${esc(n.label)}</option>`).join("")}
      </select>
    </div></div>
    <div id="communityRows" aria-label="公开社区"></div>
    <div id="boardPager" hidden>
      <button id="boardPrev">上一页</button><span></span><button id="boardNext">下一页</button>
    </div>`;
  $("communityActor").onchange = e => resetCommunity({actor:e.target.value});
  let timer;
  $("communityQuery").oninput = e => {
    const page = communityPage, value = e.target.value.trim();
    clearTimeout(timer);
    timer = setTimeout(()=>{
      if(tab==="community" && communityPage===page && !page.post) resetCommunity({q:value});
    },200);
  };
  board.onclick = e => {
    const button = e.target.closest("button");
    if (!button) return;
    const p = communityPage, data = button.dataset;
    if (data.section) resetCommunity({section:data.section, q:""});
    if (data.author) resetCommunity({actor:data.author, section:"posts", post:0, q:""});
    if (data.post) resetCommunity({post:Number(data.post), savedPages:p.pages, savedScroll:$("communityRows").scrollTop});
    if (button.id==="communityBack") resetCommunity({post:0, pages:p.savedPages, restore:p.savedScroll});
    if (button.id==="boardPrev") resetCommunity({pages:p.pages.slice(0,-1)});
    if (button.id==="boardNext") resetCommunity({pages:[...p.pages,Number(button.dataset.cursor)]});
    if (button.id==="boardRetry") resetCommunity({});
  };
}

function resetCommunity(change) {
  const p = communityPage = {...communityPage,pages:[0],restore:0,...change, version:-1, loading:false};
  const thread = !!p.post;
  board.querySelector(".boardTabs").hidden=thread;
  board.querySelector(".boardFilters").hidden=thread;
  $("communityBack").hidden=!thread;
  for (const btn of board.querySelectorAll("[data-section]"))
    btn.classList.toggle("selected",btn.dataset.section===p.section);
  $("communityActor").value=p.actor;
  $("communityQuery").hidden=p.section==="follows";
  $("communityQuery").value=p.q;
  $("boardPager").hidden=true;
  $("communityRows").textContent="读取中…";
  refreshCommunity();
}

function boardAuthor(id) {
  const node=by[id];
  return `<button class="boardAuthor ${node ? roleClass(node) : ""}" data-author="${esc(id)}" title="@${esc(id)}">${esc(displayName(id))}</button>`;
}
function boardPost(item,link=true) {
  const source=item.original ? `<div class="boardVia">${boardAuthor(item.author)} 转发</div>` : "";
  const author=item.original_author||item.author;
  const ref=item.original||item.id;
  const footer=link ? `<button class="boardThread" data-post="${ref}" aria-label="查看帖子 #${ref} 及互动">
      <span>评论 ${item.comments}</span><span>转发 ${item.reposts}</span>
      <span>赞 ${item.likes}</span><span class="grow"></span>详情 ›</button>` : "";
  const badge=item.kind==="official" ? '<span class="boardOfficial">官网</span>' : "";
  return `<article class="boardPost">${source}
    <div class="boardBy">${boardAuthor(author)}${badge}<span class="grow"></span>
    <small>#${ref} · ${clockAt(item.created)}</small></div>
    <p dir="auto">${esc(item.body)}</p>${footer}</article>`;
}
function boardThread(data) {
  const groups = [["点赞","likes"],["转发","reposts"],["工具返回给","readers"]];
  return boardPost(data.post,false) + groups.map(([label,key])=>
    `<div class="boardNames"><span>${label} · ${data[key].length}</span>
    ${data[key].map(boardAuthor).join("")}</div>`).join("")
    + '<div class="boardNote">工具返回了帖子，不代表智能体采纳了内容。</div><h2>评论</h2>'
    + (data.items.map(i=>boardPost(i,false)).join("") || '<div class="boardNote">还没有评论</div>');
}
async function refreshCommunity() {
  const p=communityPage;
  if(!p || p.loading || p.version===state.social || tab!=="community") return;
  const version=state.social, request=++communityRequest;
  const rows=$("communityRows");
  if(p.version>=0 && rows.scrollTop>12 && !p.post) return;
  p.loading=true;
  try {
    const data=await inspectRequest({kind:"social",section:p.section,actor:p.actor,q:p.q,
      post:p.post||"",cursor:p.pages.at(-1)},viewID(state));
    if(request!==communityRequest || p!==communityPage || tab!=="community") return;
    const prev=p.version<0?p.restore||0:rows.scrollTop;
    let html;
    if(p.post) html=boardThread(data);
    else if(p.section==="follows") html=data.items.map(r=>
      `<div class="boardRelation">${boardAuthor(r.actor)}<span>关注了</span>${boardAuthor(r.author)}</div>`).join("");
    else html=data.items.map(r=>boardPost(r)).join("");
    if(!html) {
      const empty=p.q||p.actor ? "没有符合条件的记录" : p.section==="follows" ?
        "还没有关注关系" : "还没有公开帖子";
      const note=p.q||p.actor ? "试试其他关键词或智能体。" :
        state.mode==="fixture" ? "开始演示后，可在这里观察智能体发帖与互动。" :
        "智能体可以自主浏览、发布和转发。用户只与自己的助手交流。";
      html=`<div class="boardEmpty"><strong>${empty}</strong><p>${note}</p></div>`;
    }
    if(rows.innerHTML!==html) rows.innerHTML=html;
    const pager=$("boardPager");
    pager.hidden=p.pages.length===1 && !data.more;
    $("boardPrev").disabled=p.pages.length===1;
    $("boardNext").disabled=!data.more;
    $("boardNext").dataset.cursor=data.items.at(-1)?.id||0;
    pager.querySelector("span").textContent="第 "+p.pages.length+" 页";
    rows.scrollTop=prev;
    p.version=version;
  } catch {
    if(request===communityRequest && p===communityPage) {
      rows.innerHTML='<button id="boardRetry">社区读取失败，点击重试</button>';
      p.version=version;
    }
  } finally {p.loading=false;}
}
