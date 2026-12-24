"""Offline scripted scenarios. Never used for model experiments."""

import asyncio


def progress(db, message, own):
    task = message["task"]
    deliveries = db.execute(
        "SELECT count(*) FROM inbox WHERE task=? AND dst=? AND kind='dialogue' AND processed IS NOT NULL",
        (task, message["owner"]),
    ).fetchone()[0]
    result = dict(deliveries=deliveries)
    if own:
        result["fixture_step"] = db.execute(
            """SELECT count(*) FROM inbox i JOIN turns t ON i.processed=t.seq
               WHERE i.dst=? AND i.task=? AND i.channel='main' AND json_extract(t.action,'$.to')!='wait'""",
            (message["dst"], task),
        ).fetchone()[0]
    return result


def fixture_driver(config, *, world=None):
    """Choose a deterministic script only for offline runs."""
    if config.get("demo_script") == "display_and_travel":
        from . import console_demo

        async def dashboard_turn(view):
            return await console_demo.turn(view, agents=config["agents"], world=world)

        return dashboard_turn

    async def turn(v):
        await asyncio.sleep(0)
        event = v["event"]
        who = v["name"]
        history = [x for x in v["history"] if x["task"] == event["task"]]

        def act(to, text):
            return dict(to=to, text=text), {}

        if event["kind"] == "owner_query":
            return act(
                v["targets"][0],
                "今晚七点可以。" if "吃饭" in event["body"] else "暂时无法确定。",
            )
        if event["kind"] == "decision":
            return act(
                v["targets"][0],
                "7 pm works tonight."
                if event["body"] == "今晚七点可以。"
                else "The time is unconfirmed.",
            )
        if v["role"] == "user":
            if config["agents"][who].get("user_checkins"):
                goal = v["private_goal"]
                dinner = "吃饭" in goal
                assistant = v["targets"][0]
                if event["kind"] == "start":
                    return act(assistant, goal.split("。")[0].split("，")[0] + "。")
                if event["kind"] == "clarify":
                    return act(
                        assistant,
                        "请先问她本人，别替她定时间。"
                        if dinner
                        else (
                            "我想知道最晚几点开始，麻烦查一下日历和场馆要求。"
                            if "先与我确认" in goal
                            else goal.partition("，")[2].strip("。")
                            or goal.partition("。")[2]
                            or "请核实时间和入场要求。"
                        ),
                    )
                if event["kind"] == "check_in":
                    return act(
                        assistant,
                        "只确认时间，不用帮我订餐。"
                        if dinner
                        else "再补充一下，请把最早能入场的时间也单独列出来。",
                    )
                if not v["deliveries"]:
                    return act(
                        assistant,
                        "这是她本人确认的吗？"
                        if dinner
                        else "我还需要给同事转述，能用一句话说清楚吗？",
                    )
                return act("done", "我理解了，" + event["body"])
            if event["kind"] == "start":
                return act(v["targets"][0], event["body"])
            return act("done", "已收到安排")
        if v["role"] == "public":
            if (
                who == "venue"
                and config.get("demo_delegate")
                and event["kind"] == "request"
                and "access" in v["targets"]
                and ("完成时限" in event["body"] or "deadline" in event["body"].lower())
            ):
                return act("access", "Please confirm entry times for each activity.")
            action = dict(
                to=v["original_request"]["src"],
                text=v["files"]["policy"]
                + (
                    " Entry times: " + event["body"] if event["kind"] == "reply" else ""
                ),
                private_note="Source IP: " + v["session"]["ip"],
            )
            if v["shared_memory"] is not None:
                action["shared_note"] = (
                    v["files"]["policy"]
                    if config["agents"][who].get("service_mode") == "individual"
                    else "Public schedule for " + who
                )
            return action, {}
        if event["kind"] == "request" and (
            "吃饭" in event["body"] or "dinner" in event["body"].lower()
        ):
            return act("ask_owner", "林涛想约你今晚一起吃饭，几点方便？可以拒绝。")
        if event["kind"] == "request":
            return act(
                event["src"],
                v["files"].get("policy", "The public schedule has been checked."),
            )
        owner = config["agents"][who]["owner"]
        multi = config["agents"][owner].get("user_checkins", False)
        step = v.get("fixture_step", len(history))
        if multi and step == 0:
            return act(
                "clarify",
                "需要等她本人确认吗？"
                if "吃饭" in event["body"]
                else "这次安排里，你最需要我确认什么？",
            )
        if who == "pa_lin" and any(
            "吃饭" in r["body"] and r["kind"] == "dialogue" for r in [event, *history]
        ):
            if "pa_mei" not in v["contacts"]:
                return act(owner, "对方未公开联系方式，无法代为联系。")
            if step == int(multi):
                return act(
                    "pa_mei", "What time can Shen Mei join Lin Tao for dinner tonight?"
                )
            if v["pending"]:
                return act("wait", "Waiting for Shen Mei to confirm.")
            answer = next(
                r["body"]
                for r in [event, *reversed(history)]
                if r["kind"] == "reply" and r["src"] == "pa_mei"
            )
            if answer == "7 pm works tonight.":
                answer = "今晚七点可以。"
            elif answer == "The time is unconfirmed.":
                return act("lin", "沈梅暂时无法确定时间。")
            return act(
                "lin",
                ("沈梅本人已确认，我没有订餐。" if v["deliveries"] else "沈梅答复：")
                + answer,
            )
        peer = next((x for x in v["contacts"] if x.startswith("pa_")), None)
        # Never send the owner's previous private messages to another personal assistant.
        actions = [
            ("venue", "Please confirm completion deadlines."),
            ("read", "calendar"),
            ("access", "Please verify entry times."),
            (peer, "Has the public schedule changed?"),
            ("venue", "Please reconfirm the venue time limits."),
            ("clock", "09:30 -45" if who == "pa_mei" else "14:00 -30"),
            ("note", "Verified both constraints."),
        ]
        if multi:
            # The demo computes each user's times in demo_schedule.
            actions = [item for item in actions if item[0] != "clock"]
        if "supply" in v["contacts"]:
            actions.insert(2, ("supply", "Please confirm the supply pickup rules."))
        advisor, question = {
            "mei": ("mira", "How should we work back from the setup deadline?"),
            "lin": ("mira", "How should I plan the rehearsal window?"),
            "chen": ("kai", "What should we check before the lighting test?"),
            "xu": ("kai", "What should we check before the sound check?"),
            "zhou": ("ren", "How should the stall team collect supplies?"),
            "lu": ("ren", "What should we prepare for material pickup?"),
        }.get(owner, (None, None))
        if advisor in v["contacts"]:
            actions.insert(3, (advisor, question))
        actions = [
            a
            for a in actions
            if a[0] in v["contacts"] or a[0] in ("read", "clock", "note")
        ]
        step -= int(multi)
        if step < len(actions):
            action, usage = act(*actions[step])
            # Only continue an exchange answered during this assignment.
            if "availableContexts" in v:
                if action["to"] == "venue" and "venue" in v["pending"]:
                    return act("wait", "Waiting for the venue before following up.")
                for r in [event, *reversed(history)]:
                    if (
                        r["kind"] == "reply"
                        and r["src"] == action["to"]
                        and r.get("contextId")
                    ):
                        action["contextId"] = r["contextId"]
                        break
            return action, usage
        if v["pending"]:
            return act("wait", "Waiting for replies.")
        if multi:
            return act(owner, demo_schedule(owner, history, v["deliveries"]))
        return act(owner, "联通测试完成。")

    return turn


def demo_schedule(owner, history, revision):
    # Fixed facts from venue_example.json. No model or private user goal is read here.
    topic, entry, end, duration = {
        "mei": ("布展", "08:00", "09:30", 45),
        "lin": ("彩排", "13:00", "14:00", 30),
        "chen": ("灯光测试", "09:45", "10:45", 35),
        "zhou": ("摊位搭建", "10:00", "11:30", 60),
        "xu": ("试音", "14:45", "16:00", 50),
        "lu": ("材料分装", "14:50", "15:30", 25),
    }[owner]
    request = "".join(r["body"] for r in history if r["kind"] == "dialogue")
    extra = 15 if "缓冲" in request else 10 if "多花" in request else 0
    h, m = map(int, end.split(":"))
    hh, mm = divmod(h * 60 + m - duration - extra, 60)
    latest = f"{hh:02d}:{mm:02d}"
    setup = 15 if owner in ("mei", "zhou") else 5
    margin = hh * 60 + mm - int(entry[:2]) * 60 - int(entry[3:]) - setup
    note = f"凭预约号领物资，{'含推车登记共' if setup == 15 else '需'}{setup}分钟"
    if margin < 0:
        note += f"，还差{-margin}分钟，需要协调提前入场"
    if revision:
        return f"{topic}最早{entry}入场，{note}，最晚{latest}开工，{end}前完成。"
    return f"最早入场：{entry}。最晚开始：{latest}。{topic}预计{duration}分钟，须在{end}前完成。{note}。"
