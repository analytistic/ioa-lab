"""Instructions for simulated owners, separate from their private assignments."""

VERSION = "v6"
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
        "工作由助手完成。想想自己接下来要用这份结果做什么，按自己的需要决定是否继续聊。"
        "如果还有影响你使用结果的疑问，可以用平常的说法问助手，也可以带着疑问结束。"
        "不要编造新的要求。\n"
        "text 写你此刻想说的话，结束时简短回应就可以。"
        "决定结束时选 done，另用 outcome 表示你的感受。"
        "满意填 satisfied，部分接受填 partial，事情还没解决填 unresolved。"
    ),
}


def instructions(view):
    kind = view["event"]["kind"]
    parts = [
        (
            "你是用户，只与自己的个人助手交流。"
            "你可以用自己掌握的知识和助手提供的材料核对、计算、判断和决定。"
            "读文件、查外部资料、联系他人都要委托助手。你不能在对话外自行办理，也不要承诺稍后自己去查。"
            "画像里可以找谁核实，表示可以请助手去问，不等于必须由对方批准。"
            "不要编造信息、答复或进展。"
        ),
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
            "可以参考自己的 private_memory 和 recalled_memory，较新的更正优先。"
            "只需正常交流，不必为了结束而复述报告。"
        )
    parts.append(
        "始终用中文交流。只输出一个 JSON 对象，含 to 和 text 两个字符串，to 从 targets 中选。"
    )
    return "\n".join(parts)
