"""Turn an approved plan into short task notices for each team."""

from .case import FACTS, TITLE


def display_value(value, unit):
    if value is None:
        return "待确认"
    if isinstance(value, bool):
        return "是" if value else "否"
    return f"{value} {unit}" if unit else str(value)


def change_summary(change):
    parts = []
    for key, value in change["updates"].items():
        spec = FACTS[key]
        parts.append(f'{spec.label}：{display_value(change["before"][key], spec.unit)} → '
                     f'{display_value(value, spec.unit)}')
    return "；".join(parts)


def sentence_text(value):
    return value.rstrip("。；;！？!? ")


def owner_notices(plan, board, history):
    if plan is None or board is None:
        return []
    lookup = {task["id"]: task for task in plan["tasks"]}
    carried = [task["title"] for task in plan["tasks"] if task.get("carried_from")]
    latest = history[-1] if history else None
    notices = []
    for lane in board["timeline"]["lanes"]:
        lines = []
        for task in lane["tasks"]:
            row = board["tasks"][task["id"]]
            timing = f'第 {row["start"]}–{row["finish"]} 小时'
            notes = []
            if row["waiting_for"]:
                waiting = "、".join(lookup[key]["title"] for key in row["waiting_for"])
                notes.append(f'等待「{waiting}」')
            if row["owner_after"] and row["owner_after"] not in row["waiting_for"]:
                notes.append(f'同组先做「{lookup[row["owner_after"]]["title"]}」')
            if notes:
                timing += "，" + "，".join(notes)
            lines.append(f'{task["title"]}（{timing}）')
        body = [f'【{TITLE} · {plan["title"]}】{lane["owner"]}']
        if board.get("deadline_hours") is not None:
            margin = board.get("deadline_margin_hours")
            margin_text = "富余 " + str(margin) + " 小时" if margin >= 0 else "超时 " + str(-margin) + " 小时"
            body.append(f'截止：距准备截止 {board["deadline_hours"]} 小时，整体排程还需 '
                        f'{board["remaining_hours"]} 小时，{margin_text}。')
        if lines:
            body.extend(f"{number}. {line}" for number, line in enumerate(lines, 1))
        else:
            body.append("本组任务已全部完成。")
        urgent = [task["title"] for task in lane["tasks"] if board["tasks"][task["id"]]["start_now"]]
        if urgent:
            body.append("请立即启动：" + "、".join(urgent) + "。")
        blocked = [task for task in lane["tasks"] if board["tasks"][task["id"]]["blocked"]]
        if blocked:
            body.append("当前阻塞：" + "；".join(
                f'{task["title"]}：{sentence_text(lookup[task["id"]]["blocker"]["note"])}'
                for task in blocked) + "。")
        if lane["completed"]:
            body.append("已完成：" + "、".join(lane["completed"]))
        if carried:
            body.append("已沿用上次完成：" + "、".join(carried))
        if latest:
            body.append(f'变更依据：变更 {len(history)}「{latest["message"]}」')
            summary = change_summary(latest)
            if summary:
                body.append(summary)
        if lines:
            body.append("完成后请回执行清单勾选，进度会同步给其他小组。")
        notices.append({"owner": lane["owner"], "title": f'{lane["owner"]} · {plan["title"]}',
                        "lines": lines, "done": not lines, "text": "\n".join(body)})
    return notices
