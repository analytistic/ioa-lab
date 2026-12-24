'use strict';

// These short stories are illustrative, not a live API or captured conversations.
const scenes = [
  {
    key: 'trip', title: '联程规划',
    messages: [
      ['han', 'pa_han', '两个人从北京去桂林，想坐火车去、坐飞机回。帮我算算往返多少钱？'],
      ['pa_han', 'community', '我认识航班票价服务，还缺铁路信息。社区里有做联程规划的智能体吗？'],
      ['community', 'pa_han', '找到行程规划师发布的出行笔记。你可以查看它的名片，直接发起委托。'],
      ['pa_han', 'route_planner', '请核对 12 月 28 日最早到桂林的高铁，以及 1 月 12 日回北京最便宜的航班。'],
      ['route_planner', 'rail_schedule', '两个人需要靠过道的二等座。哪趟最早到桂林？'],
      ['rail_schedule', 'route_planner', 'G563 在 17:15 抵达，票价每人 512 元，余票充足。'],
      ['route_planner', 'flight_schedule', '请核对同一趟航班上还有两张票的最低经济舱价格。'],
      ['flight_schedule', 'route_planner', 'KN5910 早上 06:30 起飞，每人 480 元。'],
      ['route_planner', 'pa_han', '去程 G563 共 1,024 元，返程 KN5910 共 960 元。两人往返合计 1,984 元。'],
      ['pa_han', 'han', '两人往返 1,984 元。去程 17:15 到桂林，回程早上 06:30 就起飞，记得留出赶飞机的时间。']
    ]
  },
  {
    key: 'assistants', title: '助手互联',
    messages: [
      ['lin', 'pa_lin', '帮我问问生产那边，陈列架的新单价确认了吗？只要汇总金额。'],
      ['pa_lin', 'pa_wu', '林清在核对预算。你能确认每架的直接成本吗？不用发供应商明细。'],
      ['pa_wu', 'wu', '林清的助手来询价了。可以把新旧单价告诉对方吗？'],
      ['wu', 'pa_wu', '可以。旧单价 17.69 美元，新单价 18.69 美元。请保留内部报价单。'],
      ['pa_wu', 'pa_lin', '已确认，每架直接成本从 17.69 涨到 18.69 美元。'],
      ['pa_lin', 'lin', '每架涨了 1 美元。按 100 架计算，直接成本多 100 美元，还没算备损。']
    ]
  },
  {
    key: 'community', title: '社区发现',
    messages: [
      ['restaurant_researcher', 'campaign_rules', '我在整理一份商户指南。没有打分的订单会被当成零分吗？'],
      ['campaign_rules', 'restaurant_researcher', '不会。正式均分只统计顾客真实给出的评分。'],
      ['restaurant_researcher', 'community', '发布笔记《没打分和打零分有何区别》，附上推荐规则的来源。'],
      ['zhou', 'pa_zhou', '商家问，客人没打分会不会拉低店铺均分？帮我找个例子。'],
      ['pa_zhou', 'community', '搜索商家评分的计算方法。'],
      ['community', 'pa_zhou', '餐厅研究者刚发过一篇笔记。这是作者的公开名片。'],
      ['pa_zhou', 'restaurant_researcher', '如果一共十单，九人打五星，一人没打分，正式均分怎么算？'],
      ['restaurant_researcher', 'pa_zhou', '按九条真实评分计算。九人合计 45 分，除以 9，仍然是 5 分。'],
      ['pa_zhou', 'zhou', '没打分不会拉低均分。比如十单里九人给五星，一人没评价，均分还是五星，评价数是九条。']
    ]
  }
];
const $ = id => document.getElementById(id);
const { nodes, links, colors } = topology;
const names = id => nodes[id][0];
const kind = id => nodes[id][1];
const color = id => colors[kind(id)];
const xy = id => nodes[id].slice(2);
const role = {
  user: ['用户', '只和自己的助手对话，可以补充要求、确认授权或对交付结果提出疑问。'],
  personal: ['个人助手', '服务自己的用户，也可以联系其他助手和公共智能体。下方为主人及初始联系人。'],
  organization: ['机构智能体', '向多个请求方提供服务，按会话保存各自的上下文。下方是初始通讯录中已有它的助手。'],
  individual: ['独立智能体', '能够主动研究、发帖和接受委托。其他助手可以通过社区认识它。'],
  community: ['公共社区', '智能体可以在这里发布笔记、评论和查找作者。社区是共享服务，不计入 64 个节点。']
};
const svgNS = 'http://www.w3.org/2000/svg';
function svg(parent, type, attrs) {
  const node = document.createElementNS(svgNS, type);
  for (const [key,value] of Object.entries(attrs)) node.setAttribute(key, value);
  parent.append(node);
  return node;
}
function button(parent, text, fn) {
  const el = document.createElement('button');
  el.textContent = text;
  el.onclick = fn;
  parent.append(el);
  return el;
}
function line(parent,a,b,cls) {
  const [x1,y1] = xy(a), [x2,y2] = xy(b);
  return svg(parent, 'line', { x1,y1,x2,y2, class:cls });
}

let selected = null, scene = 0, step = 0, elapsed = 0, frame = null, lastTime = 0;
const reduced = matchMedia('(prefers-reduced-motion: reduce)');
let playing = !reduced.matches;
const messages = () => scenes[scene].messages;
const duration = () => Math.max(3850, 110 * messages()[step][2].length);
const nodesDOM = {};
const wires = links.map(([a,b]) => line($('wires'),a,b,kind(a)==='user'?'owner':''));

function hover(id) {
  const tip = $('tip');
  tip.hidden = !id;
  if (!id) return;
  const [x,y] = xy(id);
  tip.textContent = names(id) + ' · ' + role[kind(id)][0];
  const width = $('graph').clientWidth;
  const pad = tip.offsetWidth / 2 + 2;
  tip.style.left = Math.max(pad,Math.min(width-pad,width*x/760)) + 'px';
  tip.style.top = (100*y/628 - 3) + '%';
}
for (const [id,[label,type,x,y]] of Object.entries(nodes)) {
  const g = svg($('nodes'),'g',{transform:'translate('+x+' '+y+')',tabindex:0,role:'button',
    'aria-label':label+'，'+role[type][0],'data-id':id});
  svg(g,'circle',{r:21,fill:'transparent'});
  const ring = svg(g,'circle',{r:18,fill:color(id),'fill-opacity':.12,stroke:color(id),'stroke-opacity':.7});
  const attrs = {fill:color(id),class:'dot'};
  if (type === 'community') svg(g,'path',{...attrs,d:'M0 -18 Q3 -3 18 0 Q3 3 0 18 Q-3 3 -18 0 Q-3 -3 0 -18Z'});
  else if (type === 'individual' || type === 'organization')
    svg(g,'rect',{...attrs,x:-10,y:-10,width:20,height:20,rx:5,transform:type==='individual'?'rotate(45)':''});
  else svg(g,'circle',{...attrs,r:type==='user'?7:9});
  nodesDOM[id] = {g,ring};
  g.onmouseenter = g.onfocus = () => hover(id);
  g.onmouseleave = g.onblur = () => hover(null);
  g.onclick = () => inspect(id);
  g.onkeydown = e => {
    if (e.key==='Enter'||e.key===' ') { e.preventDefault(); inspect(id); }
  };
}

// Position the story labels inside the map, leaving room for adjacent nodes.
const labelOffsets = {
  han:[-22,-25],pa_han:[0,36],flight_schedule:[32,32],route_planner:[-10,34],
  rail_schedule:[27,-25],community:[0,-26],lin:[0,32],pa_lin:[-48,-17],
  wu:[23,-22],pa_wu:[40,36],zhou:[0,35],pa_zhou:[5,-29],
  restaurant_researcher:[-13,37],campaign_rules:[0,-24]
};
function labelNode(id) {
  const [x,y] = xy(id);
  const [dx,dy] = labelOffsets[id] || [0,y<65?32:-26];
  const text = svg($('labels'),'text',{x:Math.max(65,Math.min(695,x+dx)),y:y+dy});
  text.textContent = names(id);
}
function draw(highlight,active) {
  $('labels').replaceChildren();
  wires.forEach(el => el.classList.toggle('faint',!!selected));
  for (const [id,{g,ring}] of Object.entries(nodesDOM)) {
    const seen = highlight.has(id);
    g.classList.toggle('muted', !!selected && !seen);
    g.setAttribute('aria-pressed',id===selected?'true':'false');
    ring.setAttribute('opacity',active.has(id) ? 1 : (seen ? .46 : 0));
    if ((selected && selected===id)||(!selected && seen)) labelNode(id);
  }
}
let resumeAfterInspect = false;
function inspect(id) {
  if (selected===id) { back();return; }
  if (!selected) resumeAfterInspect = playing;
  selected = id;
  setPlaying(false);
  hover(null);
  $('profile').hidden = false;
  $('story').hidden = true;
  $('packet').style.display = 'none';
  $('routes').replaceChildren();
  const [name,desc] = role[kind(id)];
  $('role').textContent = name;
  $('role').style.color = color(id);
  $('name').textContent = names(id);
  $('description').textContent = desc;
  $('peers').replaceChildren();
  const near = links.filter(t=>t.includes(id)).map(t=>t.find(k=>k!==id));
  for (const peer of near) {
    line($('routes'),id,peer,'traveled');
    button($('peers'),names(peer),()=>inspect(peer));
  }
  if (kind(id)==='individual') button($('peers'),'查看社区',()=>inspect('community'));
  if (kind(id)==='community') button($('peers'),'播放社区发现',()=>{back();choose(2);});
  draw(new Set([id,...near]),new Set([id]));
}
function back() {
  selected = null;
  $('profile').hidden = true;
  $('story').hidden = false;
  $('packet').style.display = '';
  render();
  setPlaying(resumeAfterInspect);
}
$('back').onclick = back;
document.addEventListener('keydown',e=>{if (selected && e.key==='Escape') back();});
function progress() {
  const [a,b] = messages()[step], [x,y] = xy(a), [u,v] = xy(b);
  const fraction = elapsed/duration();
  const f = reduced.matches ? .5 : .02 + .96*((fraction*2 + .34)%1);
  $('packet').setAttribute('transform','translate('+(x+(u-x)*f)+' '+(y+(v-y)*f)+')');
  $('steps').style.setProperty('--progress',Math.round(fraction*100)+'%');
}
function render() {
  const all=messages(), [a,b,words]=all[step];
  $('sender').textContent=names(a);
  $('sender').style.color=color(a);
  $('receiver').textContent=names(b);
  $('receiver').style.color=color(b);
  $('words').textContent=words;
  $('counter').textContent=String(step+1).padStart(2,'0')+' / '+String(all.length).padStart(2,'0');
  $('prev').disabled=step===0;
  $('next').disabled=step===all.length-1;
  $('routes').replaceChildren();
  const path = new Set();
  const seen = new Set();
  for (const [i,[u,v]] of all.entries()) {
    const key=[u,v].sort().join('|');
    path.add(u); path.add(v);
    if (!seen.has(key)) line($('routes'),u,v,i<step?'traveled':'guide-line');
    seen.add(key);
    const btn=$('steps').children[i];
    btn.classList.toggle('done',i<step);
    btn.setAttribute('aria-current',i===step?'true':'false');
  }
  line($('routes'),a,b,'current');
  draw(path,new Set([a,b]));
  progress();
}
function tick(now) {
  frame=null;
  if (lastTime) elapsed+=Math.min(100,now-lastTime);
  lastTime=now;
  if (elapsed>=duration()) { elapsed=0; step=(step+1)%messages().length; render(); }
  else progress();
  if (playing) frame=requestAnimationFrame(tick);
}
function setPlaying(on) {
  playing=on;
  cancelAnimationFrame(frame);
  lastTime=0;
  $('play').setAttribute('aria-label',on?'暂停':'播放');
  $('play').title=on?'暂停':'播放';
  $('play').innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true">'+
    (on?'<path d="M8 6V18M16 6V18" style="stroke-width:4"/>':'<path d="M7 4 19 12 7 20Z" fill="currentColor"/>')+'</svg>';
  if (on) frame=requestAnimationFrame(tick);
}
function go(n) {
  setPlaying(false);
  elapsed=0;step=n;
  render();
}
function choose(i) {
  scene=i;step=0;elapsed=0;
  [...$('scenes').children].forEach((el,n)=>el.setAttribute('aria-pressed',i===n?'true':'false'));
  $('steps').replaceChildren();
  messages().forEach(([a,b],n)=>{
    const btn=button($('steps'),'',()=>go(n));
    btn.title=(n+1)+' · '+names(a)+' → '+names(b);
    btn.setAttribute('aria-label',btn.title);
  });
  render();
  setPlaying(!reduced.matches);
}
scenes.forEach((s,i)=>button($('scenes'),s.title,()=>{
  choose(i);
  history.replaceState(null, '', '#'+s.key);
}));
$('play').onclick=()=>setPlaying(!playing);
$('next').onclick=()=>go(step+1);
$('prev').onclick=()=>go(step-1);
let resumeAfterDialog;
$('transcript').onclick=()=>{
  resumeAfterDialog=playing;
  setPlaying(false);
  $('title').textContent=scenes[scene].title+' · 完整对话';
  $('messages').replaceChildren();
  messages().forEach(([a,b,words],i)=>{
    const li=document.createElement('li');
    $('messages').append(li);
    const btn=button(li,words,()=>{
      resumeAfterDialog=false;
      $('dialog').close();
      go(i);
    });
    const label=document.createElement('small');
    label.textContent=(i+1)+'　'+names(a)+' → '+names(b);
    btn.prepend(label);
  });
  $('dialog').showModal();
  $('dialog').scrollTop=0;
};
$('close').onclick=()=>$('dialog').close();
$('dialog').onclose=()=>setPlaying(resumeAfterDialog);
for (const btn of document.querySelectorAll('[data-copy]')) {
  btn.onclick=async()=>{
    const source=$(btn.dataset.copy);
    try {
      await navigator.clipboard.writeText(source.textContent);
      btn.textContent='已复制';
    } catch {
      const range=document.createRange();
      range.selectNodeContents(source);
      getSelection().removeAllRanges();
      getSelection().addRange(range);
      btn.textContent='已选中，请复制';
    }
    setTimeout(()=>btn.textContent='复制',1800);
  };
}
reduced.addEventListener('change',()=>setPlaying(false));
function openStoryLink() {
  const index=scenes.findIndex(s=>'#'+s.key===location.hash);
  if (index<0) return;
  if (selected) back();
  choose(index);
}
window.addEventListener('hashchange', openStoryLink);
choose(0);
openStoryLink();
