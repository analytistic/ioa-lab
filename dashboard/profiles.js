// A form edits one global model at a time. Keep unsaved fields out of polling state.
const profilesDialog = $("profilesDialog");
let profileEdit;

// Display binary k units. Requests and experiment records always use whole tokens.
const TOKENS_PER_K = 1024;
function formatTokenLimit(tokens) {
  return tokens == null ? "" : tokens / TOKENS_PER_K + "k";
}
function readTokenLimit(field) {
  const text = field.value.trim();
  if (!text) return null;
  const match = /^(\d+(?:\.\d*)?|\.\d+)\s*k?$/i.exec(text);
  const tokens = match ? Math.round(Number(match[1]) * TOKENS_PER_K) : NaN;
  return Number.isSafeInteger(tokens) && tokens > 0 && tokens <= 2147483647 ? tokens : NaN;
}
for (const field of [$("profileLimit"), $("profileBudget")]) {
  field.onfocus = () => field.select();
  field.onblur = () => {
    const tokens = readTokenLimit(field);
    if (!Number.isNaN(tokens)) field.value = formatTokenLimit(tokens);
  };
}


function showProfiles() {
  if (!state?.profiles) return;
  const current = state.profiles.find(p => p.model === state.default_model);
  editProfile(current || state.profiles[0]);
  profilesDialog.showModal();
}
function effortChoices(value="") {
  const isHy = ["hy4","hy4-flash","hy4-preview"].includes($("profileModel").value.trim());
  const values = isHy ? ["","high","no_think"] : ["","minimal","low","medium","high","xhigh","max","no_think","budget"];
  const names = {"":"接口默认", high:"高 · high", no_think:"关闭思考", budget:"指定思考预算"};
  const select = $("profileEffort");
  select.replaceChildren(...values.map(key => new Option(names[key] || key,key)));
  select.value = values.includes(value) ? value : "";
  updateProfileFields();
}
function updateProfileFields() {
  const budget = $("profileEffort").value === "budget";
  $("budgetField").hidden = !budget;
  $("profileBudget").disabled = !budget;
  $("profileBudget").required = budget;
  $("lengthHint").textContent = budget ? "1k = 1,024 tokens。仅在接口支持时设置思考预算，并为回答留出空间。" :
    "1k = 1,024 tokens。生成上限包含思考和回答，留空沿用原设置。";
  const enabled = $("profileEnabled").checked;
  $("powerLabel").textContent = enabled ? "已启用" : "已关闭";
  $("allField").hidden = !enabled || state.mode !== "model" || state.completed;
  const used = Object.values(state.models).filter(m => m === profileEdit.model).length;
  $("replaceField").hidden = enabled || !used || state.status !== "running";
  $("replaceModel").required = !$("replaceField").hidden;
  $("replaceModel").disabled = $("replaceField").hidden;
  if (!$("replaceField").hidden && $("replaceModel").options.length === 1)
    $("profileError").textContent = "请先启用另一个模型，以便接替当前节点。";
  else $("profileError").textContent = "";
}
function editProfile(profile) {
  const entries = state.profiles;
  const model = profile?.model || "";
  profileEdit = {view:viewID(state),model,revision:profile?.revision || 0};
  const list = $("profileList");
  list.replaceChildren();
  for (const item of entries) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.setAttribute("aria-pressed",String(item.model === model));
    const count = Object.values(state.models).filter(m=>m===item.model).length;
    const enabled = item.enabled && item.has_key;
    const status = !item.enabled ? "已关闭" : !item.has_key ? "待配置" : count ? count+" 个节点" : "已启用";
    btn.innerHTML = '<i class="'+(enabled ? "on" : "")+'"></i><span>'+esc(item.model)+'</span><small>'+status+'</small>';
    btn.title = item.model + " · " + status;
    btn.onclick = () => editProfile(state.profiles.find(x=>x.model===item.model));
    list.append(btn);
  }
  $("profileTitle").textContent = model || "添加模型";
  $("newModelField").hidden = !!model;
  $("profileModel").disabled = !!model;
  $("profileModel").value = model;
  $("profileEnabled").checked = profile?.enabled ?? true;
  $("profileUrl").value = profile?.url || "";
  $("profileKey").value = "";
  $("profileKey").placeholder = profile?.has_key ? "已配置，留空保留原密钥" : "填写接口密钥";
  $("profileLimit").value = formatTokenLimit(profile?.max_tokens);
  $("profileBudget").value = formatTokenLimit(profile?.thinking_budget);
  $("applyAll").checked = false;
  $("allCaption").textContent = "同时切换 "+(state.experiment || "")+" 全部节点到此模型";
  const alternatives=entries.filter(x=>x.enabled && x.has_key && x.model!==model);
  $("replaceModel").replaceChildren(new Option("选择替代模型",""),...alternatives.map(x=>new Option(x.model,x.model)));
  effortChoices(profile?.thinking_budget ? "budget" : profile?.reasoning_effort);
  if (!model) $("profileModel").focus();
}
$("profilesButton").onclick = showProfiles;
$("profileEnabled").onchange = updateProfileFields;
$("profileEffort").onchange = updateProfileFields;
$("profileModel").oninput = () => effortChoices($("profileEffort").value);
$("newProfile").onclick = () => editProfile();
$("closeProfiles").onclick = $("cancelProfile").onclick = () => profilesDialog.close();
profilesDialog.onclose = () => { $("profileKey").value = ""; profileEdit = null; };
$("profileForm").onsubmit = async event => {
  event.preventDefault();
  const edit = profileEdit;
  const model = edit.model || $("profileModel").value.trim();
  const error = msg => { if (profileEdit === edit) $("profileError").textContent = msg; };
  if (!edit.model && state.profiles.some(p=>p.model===model)) return error("模型 ID 已存在，请从列表中选择。");
  const effort = $("profileEffort").value;
  const limit = readTokenLimit($("profileLimit"));
  const budget = effort === "budget" ? readTokenLimit($("profileBudget")) : null;
  if (Number.isNaN(limit) || Number.isNaN(budget) || (effort === "budget" && !budget))
    return error("请用 k 为单位输入正数，如 32k 或 0.5k。");
  if (limit && budget && budget >= limit) return error("思考预算须小于生成上限。");
  $("saveProfile").disabled = true;
  try {
    const result = await update({
      ...edit, op:"model_profile", model,
      url:$("profileUrl").value.trim(),key:$("profileKey").value.trim(),
      enabled:$("profileEnabled").checked,
      max_tokens:limit,
      reasoning_effort:effort==="budget" ? "" : effort,
      thinking_budget:budget,
      replacement:$("replaceField").hidden ? "" : $("replaceModel").value,
      apply_all:!$("allField").hidden && $("applyAll").checked,
    },error);
    if(result && edit === profileEdit) {
      profilesDialog.close();
      toast(model+" 已保存，下次请求生效");
    }
  } finally { $("saveProfile").disabled=false; }
};
