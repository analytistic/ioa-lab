// Only the selected sidebar view loads history. The graph keeps polling independently.
const inspectPanel = $("inspection");
const labels = {
  infer: "推理", rpm_wait: "排队中", tool: "工具", message: "消息", retry: "重试",
  done: "结束", model: "切换模型", excluded: "旧版重复任务已排除",
};
const messageKinds = {
  request:"委托", reply:"回信", clarify:"澄清", dialogue:"对话", owner_query:"请示", decision:"确认",
};
const userOutcomes = {satisfied:"用户满意", partial:"部分接受", unresolved:"未解决"};
let panelView, inspectSerial=0, lastLoad=0, loadingHistory=false;
const isInspect = () => tab==="history" || tab==="statistics";
const displayName = id => by[id]?.label || id;
const clockAt = seconds => new Date(seconds*1000).toTimeString().slice(0,8);
const durationText = ms => ms==null ? "—" : ms<1 ? "<1 ms" : ms<1000 ? Math.round(ms)+" ms" : (ms/1000).toFixed(1)+" s";
const kv = (key,value) => `<div class="metric"><span>${esc(key)}</span><b>${esc(value)}</b></div>`;

async function inspectRequest(params, view) {
  const response=await fetch(API+"/inspect?"+new URLSearchParams({...params,view}));
  const body=await response.json();
  if (!response.ok || body.view!==view || view!==viewID(state)) throw Error("实验已切换或读取失败");
  return body;
}

function historyButton(task, title="查看轨迹") {
  return `<button class="subButton" data-trace="${esc(task)}">${title}</button>`;
}

function initInspection(options={}) {
  ++inspectSerial;
  loadingHistory=false;
  inspectPanel.hidden=!isInspect();
  if(!isInspect() || !state) return;
  panelView={kind:tab==="statistics"?"report":"events",task:"",actor:"",owner:"",phase:"",q:"",
    ...options, view:viewID(state), stack:[], cursor:""};
  const p=panelView;
  const optionsFor=nodes=>nodes.map(n=>`<option value="${esc(n.id)}">${esc(n.label)}</option>`).join("");
  let controls="";
  if(p.kind==="report"){
    controls='<strong>运行报告</strong><span class="grow"></span><button id="saveReport">导出 JSON</button>';
  }else if(p.task){
    controls='<button id="backList">‹ 任务列表</button><span class="grow"></span>';
  }else{
    controls=`<button data-section="events" class="${p.kind==="events"?"selected":""}">事件流</button><button data-section="tasks" class="${p.kind==="tasks"?"selected":""}">任务轨迹</button><span class="grow"></span>`;
  }
  let filters="";
  if(p.kind!=="report"){
    if(!p.task) filters+=`<select data-field="owner" aria-label="按发起人筛选"><option value="">全部发起人</option>${optionsFor(state.nodes.filter(n=>n.agenda||n.initiative))}</select>`;
    if(p.kind==="events"){
      filters+=`<select data-field="actor" aria-label="按节点筛选"><option value="">全部节点</option>${optionsFor(state.nodes)}</select>
      <select data-field="phase" aria-label="按事件筛选"><option value="">全部事件</option>${Object.entries(labels).map(([k,v])=>`<option value="${k}">${v}</option>`).join("")}</select>`;
    }else filters+='<input id="searchTask" type="search" placeholder="任务编号或内容" aria-label="查找任务">';
  }
  inspectPanel.innerHTML=`<div class="inspectControls">${controls}<button id="reloadHistory" title="刷新当前页">刷新</button></div>
     <div class="historyFilters">${filters}</div><div id="historyRows"></div>`;
  inspectPanel.scrollTop=0;
  for(const select of inspectPanel.querySelectorAll("select")){
    const field=select.dataset.field;
    select.value=p[field];
    select.onchange=()=>{p[field]=select.value; resetPage();};
  }
  if($("searchTask")){
    let timer;
    $("searchTask").value=p.q;
    $("searchTask").oninput=e=>{
      p.q=e.target.value.trim();clearTimeout(timer);
      timer=setTimeout(()=>{if(panelView===p && isInspect())resetPage();},260);
    };
  }
  loadHistory();
}
function resetPage(){
  panelView.cursor="";
  panelView.stack=[];
  loadHistory();
}
function jumpHistory(options) {
  openView("history","",options);
}
function refreshHistory() {
  if(!isInspect())return;
  const p=panelView;
  if(!p || p.view!==viewID(state)) return initInspection();
  if(loadingHistory || p.cursor || inspectPanel.hidden || $aside.hidden || inspectPanel.scrollTop>28 ||
     inspectPanel.querySelector("details[open],input:focus,select:focus"))return;
  if(p.status!==state.status || (state.status!=="idle" && Date.now()-lastLoad>(p.kind==="report"?10000:2700)))loadHistory(true);
}

async function loadHistory(auto=false) {
  const p=panelView, serial=++inspectSerial;
  const {kind,task,actor,owner,phase,q,cursor,view}=p;
  loadingHistory=true;
  lastLoad=Date.now();
  p.status=state.status;
  if(!auto) $("historyRows").innerHTML='<p class="note">读取中…</p>';
  try {
    const data=await inspectRequest({kind,task,actor,owner,phase,q,cursor},view);
    if(serial!==inspectSerial || !isInspect())return;
    if(auto && inspectPanel.querySelector("details[open]"))return;
    p.data=data;
    let html="";
    if(kind==="report") html=reportHtml(data);
    else {
      if(data.task) html+=`<section class="traceHeading"><small>${esc(task)} · ${esc(displayName(data.task.owner))}</small><p>${esc(taskTitle(data.task))}</p></section>`;
      const items=data.items;
      if(items.length)html+=items.map(kind==="events"?eventHtml:taskHtml).join("");
      else html+='<p class="note">当前条件下还没有记录。</p>';
      if(data.more || p.stack.length)html+=`<div class="inspectControls"><button id="prevPage" ${p.stack.length?"":"disabled"}>上一页</button><span class="grow"></span>第 ${p.stack.length+1} 页<span class="grow"></span><button id="nextPage" ${data.more?"":"disabled"}>下一页</button></div>`;
    }
    $("historyRows").innerHTML=html;
    if(!auto)inspectPanel.scrollTop=0;
  }catch(e){
    if(serial===inspectSerial)$("historyRows").innerHTML='<p class="note">读取失败，请刷新重试。</p>';
  }finally{if(serial===inspectSerial)loadingHistory=false;}
}
function taskTitle(t) {
  const w=by[t.owner]?.initiative;
  return w && w.current && !t.closed ? w.current : t.request;
}
function taskHtml(t) {
  const status=t.finished===null?"重复任务 · 已排除":t.finished?(userOutcomes[t.outcome]||"已结束"):"进行中";
  return `<button class="historyTask" data-trace="${esc(t.id)}">
    <time>${esc(t.id)} · ${clockAt(t.opened)} · ${status}</time>
    <span>${esc(displayName(t.owner))} · ${esc(taskTitle(t))}</span>
    <small>${t.messages} 条消息　${t.calls} 次调用</small></button>`;
}
function eventHtml(e) {
  const name=e.kind==="message" ? messageKinds[e.name] : e.kind==="tool"?toolLabels[e.name]||e.name:labels[e.kind];
  const route=displayName(e.actor)+(e.peer?" → "+displayName(e.peer):"");
  const timing=e.error ? (e.error==="DispatchStopped"?"已暂停":e.error==="RateLimited"?"429":e.error) :
    e.ended==null ? (e.closed?"已结束":e.kind==="message"?"待接手":"进行中") :
    ["done","retry","model","excluded"].includes(e.kind)?"":durationText((e.ended-e.started)*1000);
  return `<details class="eventLine" data-event="${e.id}"><summary>
    <div><time>${clockAt(e.started)}</time><b data-phase="${e.kind}">${esc(name)}</b><small>${esc(timing)}</small></div>
    <span>${esc(route)}</span>
    ${e.preview?`<p>${esc(e.preview)}</p>`:""}
    <small>${esc([panelView.task?"":e.task,e.kind==="model"?e.name:e.model].filter(Boolean).join(" · "))}</small>
    </summary><div class="eventBody"></div></details>`;
}

inspectPanel.addEventListener("toggle",async e=>{
  const row=e.target;
  if(!row.open || !row.dataset.event || row.dataset.loaded)return;
  row.dataset.loaded="1";
  const box=row.querySelector(".eventBody");
  const p=panelView;
  box.textContent="读取中…";
  try{
    const a=await inspectRequest({kind:"event",id:row.dataset.event},p.view);
    let html=a.msg?kv("消息","#"+a.msg):"";
    if(a.model)html+=kv("实际模型",a.model)+kv("调用",a.adapter+" · 第 "+a.attempt+" 次尝试");
    if(a.generation && a.kind==="infer") {
      const g=a.generation;
      if(g.max_tokens) html+=kv("生成上限",formatTokenLimit(g.max_tokens));
      if(g.reasoning_effort) html+=kv("推理强度",g.reasoning_effort);
      if(g.thinking_budget) html+=kv("思考预算",formatTokenLimit(g.thinking_budget));
      if(g.revision) html+=kv("配置版本",g.revision);
      if(g.user_prompt) html+=kv("用户提示词",g.user_prompt);
    }
    if(a.kind==="done" && userOutcomes[a.name])html+=kv("结束原因",userOutcomes[a.name]);
    if(a.name && a.kind==="model")html+=kv("切换至",a.name);
    if(a.retry_after!=null)html+=kv("服务要求等待",a.retry_after+" s");
    if(a.retry_delay!=null)html+=kv("计划重试",durationText(a.retry_delay*1000));
    if(a.kind==="message" && a.ended) html+=kv("发送至首次接手",durationText((a.ended-a.started)*1000));
    if(a.reply)html+=kv("关联消息","#"+a.reply);
    for(const [label,value] of [["内容",a.text],["输入",a.input],["结果",a.result],["用量",a.usage],["会话",a.contextId]]){
      if(value!=null)html+=`<small>${label}</small><pre>${esc(typeof value==="string"?value:JSON.stringify(value,null,2))}</pre>`;
    }
    if(a.task && !p.task)html+=historyButton(a.task);
    box.innerHTML=html;
  }catch{box.textContent="读取失败，收起后重试";delete row.dataset.loaded;}
},true);
function reportHtml(d) {
  const owners=d.owners.filter(o=>d.users.includes(o.owner));
  const n=owners.reduce((s,o)=>s+o.completed,0);
  const running=owners.reduce((s,o)=>s+o.total-o.completed,0);
  let html=`<p class="reportHint">${esc(d.view)} · ${clockAt(d.generated)} · ${d.active?"运行中":d.completed?"已完成":d.calls||d.messages?"已停止":"待启动"}</p>`;
  html+=kv("已结束委托",n)+kv("进行中",running)+kv("网络消息",d.messages);
  const excluded=owners.reduce((sum,o)=>sum+(o.excluded||0),0);
  if(excluded) html+=kv("已排除旧版重复委托",excluded);
  if(d.view!=="fixture"){
    for(const p of d.user_prompt_versions||[])html+=kv("用户提示词 "+p.version,clockAt(p.first_use)+" · 首次调用 #"+p.first_call);
    if(Object.keys(d.user_outcomes||{}).length){
      let unmarked=n;
      for(const [key,label] of Object.entries(userOutcomes)){
        const count=d.user_outcomes[key]||0;
        html+=kv(label,count);
        unmarked-=count;
      }
      if(unmarked>0)html+=kv("结束原因未标注",unmarked);
    }
    html+=kv("模型请求",d.calls)+kv("失败或未采纳",d.errors)+kv("其中 429",d.limited)
      +kv("已报告 Token",d.tokens == null ? "—" : (d.tokens / TOKENS_PER_K).toLocaleString("zh-CN",{maximumFractionDigits:2})+"k")+kv("用量覆盖",d.usage_calls+" / "+d.calls);
    for(const m of d.models)html+=kv(m.model+" · "+m.adapter,m.calls+" 次");
    if(d.mixed_tasks.length){
      html+='<h3>同一任务中切换过模型</h3>';
      for(const m of d.mixed_tasks)html+=historyButton(m.task,esc(m.task+" · "+displayName(m.actor)));
    }
  }
  if (d.social) {
    const s=d.social;
    html+='<h3>智能体社区</h3>'+(s.official ? kv("官网帖",s.official) : "")+kv("原创帖子",s.posts)+kv("转发",s.reposts)
      +kv("评论",s.comments)+kv("点赞",s.likes)+kv("关注关系",s.follows)
      +kv("工具返回的帖子与评论次数",s.reads);
  }
  html+='<h3>任务结束进度</h3>';
  for(const x of d.owners)html+=kv(displayName(x.owner),x.completed+" / "+x.total);
  const metrics={message:"消息等候",rpm_wait:"排队中",infer:"模型请求",tool:"工具执行"};
  html+='<h3>各阶段耗时</h3><div class="latency"><span>阶段</span><span>中位数</span><span>P95</span></div>';
  const timing=(label,t)=>`<div class="latency"><span>${esc(label)}</span><b>${durationText(t?.p50_ms)}</b><b>${durationText(t?.p95_ms)}</b></div>`;
  for(const [k,v] of Object.entries(metrics))html+=timing(v,d.phases[k]);
  if(Object.keys(d.tools).length){
    html+='<h3>工具调用</h3>';
    for(const [k,t] of Object.entries(d.tools))html+=timing((toolLabels[k]||k)+" × "+t.count,t);
  }
  if(d.docker_enabled){
    const active=state.nodes.flatMap(n=>n.activity).filter(a=>d.docker_tools.includes(a.tool)).length;
    html+=kv("本实验运行中容器",d.running_containers??"无法读取")+kv("沙盒相关工具执行中",active);
  }
  return html+`<p class="note">${esc(d.note)} P95 表示 95% 的记录耗时不超过该值。</p>`;
}
inspectPanel.onclick=e=>{
  const b=e.target.closest("button");
  if(!b)return;
  const p=panelView;
  if(b.dataset.section)return initInspection({kind:b.dataset.section,owner:p.owner});
  if(b.dataset.trace)return initInspection({task:b.dataset.trace,back:{owner:p.owner,q:p.q}});
  if(b.id==="backList")return initInspection({kind:"tasks",...p.back});
  if(b.id==="reloadHistory")return loadHistory();
  if(b.id==="nextPage"){p.stack.push(p.cursor);p.cursor=p.data.items.at(-1).cursor;return loadHistory();}
  if(b.id==="prevPage"){p.cursor=p.stack.pop();return loadHistory();}
  if(b.id==="saveReport" && p.data?.view===viewID(state)){
    const link=document.createElement("a");
    link.href=URL.createObjectURL(new Blob([JSON.stringify(p.data,null,2)],{type:"application/json"}));
    link.download=p.view+"-report.json";
    link.click();
    setTimeout(()=>URL.revokeObjectURL(link.href),1000);
  }
};
function editNodeModel(n) {
  const view=viewID(state);
  const current=state.models[n.id];
  const dlg=$("modelDialog");
  $("modelNode").textContent=n.label;
  const options=state.profiles.filter(p=>p.enabled && p.has_key).map(p=>p.model);
  $("modelId").replaceChildren(...options.map(m=>new Option(m,m)));
  if(options.includes(current)) $("modelId").value=current;
  $("modelDefault").disabled=!options.includes(state.default_model);
  $("saveModel").disabled=!options.length;
  $("modelDefault").onclick=()=>{$("modelId").value=state.default_model;};
  $("modelForm").onsubmit=async e=>{
    e.preventDefault();
    if(view!==viewID(state))return dlg.close();
    const value=$("modelId").value.trim();
    $("saveModel").disabled=true;
    try{
      const result=await update({op:"node_model",node:n.id,view,value});
      if(result?.models?.[n.id]===value){dlg.close();toast(n.label+" · "+value+"，下一次请求生效");}
      else $("modelError").textContent="未能保存，请核对模型 ID 和当前实验。";
    }finally{$("saveModel").disabled=false;}
  };
  $("modelError").textContent=options.length?"":"请在顶栏「模型配置」启用模型";
  dlg.showModal();$("modelId").focus();
}
$("cancelModel").onclick=()=>$("modelDialog").close();
