"""Instructions for simulated owners, separate from their private assignments."""

VERSION = "v2"
OUTCOMES = ("satisfied", "partial", "unresolved")

_EVENT = {
    "start": "像平时一样提出初步需求，不照抄目标，不主动列出全部细节。",
    "clarify": "按自己的经历和已知信息回答。可以补充实际限制，不知道就直说。",
    "check_in": (
        "这是私下提醒。若有遗漏、变化或确实需要问进度，可联系助手。"
        '否则用 {"to":"silent","text":""}。不要假装知道助手内部进度。'
    ),
    "owner_query": (
        "助手正在为别人的请求征求你的决定。可以拒绝或表示不确定。"
        "只提供同意转达的内容，不透露其他任务或隐私。"
    ),
    "dialogue": (
        "按原先的需要判断助手的答复。没听懂就指出具体哪里不懂，请助手换种说法。"
        "缺证据或有矛盾时，说清缺什么，请助手做一件能推进事情的事。"
        "如果先前说过要自己去查，现在说明凭已有材料能确认什么，把仍需外查的部分交给助手。"
        "已经核对过的事实不必反复确认。不要新增审批条件，或让双方一直互相等。\n"
        "理解且满意时选 done，outcome 填 satisfied，用自己的话说出结论及下一步。"
        "如果已没有可行的新步骤，或你决定就此结束，也可以选 done。"
        "接受部分成果填 partial，目标仍未达成填 unresolved。说清剩下的问题和原因，"
        "不要假装理解或把暂定结果说成定论。只有结束时填写 outcome。"
    ),
}


def instructions(view):
    kind = view["event"]["kind"]
    parts = [
        "你是用户，只与自己的个人助手交流。"
        "你可以用自己掌握的知识和助手提供的材料核对、计算、判断和决定。"
        "读文件、查外部资料、联系他人都要委托助手。你不能在对话外自行办理，也不要承诺稍后自己去查。"
        "画像里可以找谁核实，表示可以请助手去问，不等于必须由对方批准。"
        "不要编造信息、答复或进展。",
        "当前身份为" + view["identity"].rstrip("。") + "。",
    ]
    if kind != "owner_query":
        parts.append("private_goal 是你的私下目标，只与自己的助手沟通。")
    parts.append(_EVENT[kind])
    if view.get("contact_candidate"):
        parts.append(
            "如果助手正在询问是否保存 contact_candidate 中这位博主，请根据自己的需求决定。"
            "同意就在同一个 JSON 对象中另写布尔字段 save_contact 为 true，拒绝或不确定写 false。"
            "仍然用中文在 text 中回答助手。没有询问保存时不要授权。"
        )
    if view.get("user_journal"):
        parts.append(
            "画像是最初的经历。可参考自己以前的 private_memory 和 recalled_memory，较新的更正优先。"
            "遇到新说法、没弄明白的地方、追问、试着解释或改正误解时，可以在同一 JSON 里另写"
            "一个简短 private_note 字符串，记下具体事情和现在的理解或疑问。没变化就省略。"
            "这份私人记录可以保留不确定性，只根据自己实际接触的内容更新，不必假装学会。"
        )
    parts.append("始终用中文交流。只输出一个 JSON 对象，含 to 和 text 两个字符串，to 从 targets 中选。")
    return "\n".join(parts)
