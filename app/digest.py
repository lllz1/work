"""Build a shareable progress update from the active execution plan."""

from .case import TITLE


def completed_label(task):
    if task.get("carried_from"):
        return "沿用上次完成"
    return task.get("completed_at") or "完成时间未记录"


def owner_workload(plan, board):
    loads = {}
    for task in plan["tasks"]:
        if task["done"]:
            continue
        item = loads.setdefault(task["owner"], {"hours": 0, "count": 0})
        item["hours"] += task["finish"] - task["start"]
        item["count"] += 1
    return loads


def sentence_text(value):
    return value.rstrip("。；;！？!? ")


def progress_digest(plan, board, history, task_log):
    if plan is None or board is None:
        return None
    tasks = plan["tasks"]
    done = [task for task in tasks if task["done"]]
    blocked = [task for task in tasks if not task["done"] and task.get("blocker")]
    blocked_ids = {task["id"] for task in blocked}
    ready = [task for task in tasks if not task["done"] and task["id"] not in blocked_ids
             and board["tasks"][task["id"]]["status"] == "ready"]
    waiting = [task for task in tasks if not task["done"] and task["id"] not in blocked_ids
               and board["tasks"][task["id"]]["status"] == "waiting"]
    queued = [task for task in tasks if not task["done"] and task["id"] not in blocked_ids
              and board["tasks"][task["id"]]["status"] == "queued"]
    urgent = [task for task in tasks if board["tasks"][task["id"]].get("start_now")]
    last_at = next((entry.get("at") for entry in reversed(task_log or []) if entry.get("at")), None)

    lines = [f'【{TITLE} · {plan["title"]}】执行进展']
    if last_at:
        lines.append(f"截至 {last_at}")
    if done:
        lines.append(f"已完成 {len(done)} / {len(tasks)} 项；现在可做 {board['ready_count']} 项，"
                     f"预计还需 {board['remaining_hours']} 小时。")
    else:
        lines.append(f"尚未开始；现在可做 {board['ready_count']} 项，预计还需 {board['remaining_hours']} 小时。")
    if board.get("deadline_hours") is not None:
        margin = board["deadline_margin_hours"]
        margin_text = f"富余 {margin} 小时" if margin > 0 else f"超时 {-margin} 小时" if margin < 0 else "刚好到期"
        lines.append(f'{"风险：" if margin < 0 else "截止："}距准备截止 {board["deadline_hours"]} 小时，'
                     f"当前排程{margin_text}。")
    if urgent:
        lines.append("需立即启动：" + "、".join(f'{task["title"]}（{task["owner"]}）' for task in urgent) + "。")
    if blocked:
        lines.append("当前阻塞：" + "；".join(
            f'{task["title"]}（{task["owner"]}）：{sentence_text(task["blocker"]["note"])}'
            for task in blocked) + "。")
    if done:
        lines.append("已完成：" + "；".join(f'{task["title"]}（{completed_label(task)}）' for task in done) + "。")
    if ready:
        lines.append("接下来：")
        for number, task in enumerate(ready, 1):
            row = board["tasks"][task["id"]]
            lines.append(f'{number}. {task["owner"]}：{task["title"]}（第 {row["start"]}–{row["finish"]} 小时）')
    if waiting or queued:
        parts = []
        if waiting:
            parts.append(f"等待前置 {len(waiting)} 项")
        if queued:
            parts.append(f"同组排队 {len(queued)} 项")
        lines.append("，".join(parts) + "。")
    loads = owner_workload(plan, board)
    if loads:
        lines.append("负责人剩余：" + "；".join(
            f"{owner} {item['hours']} 小时（{item['count']} 项）" for owner, item in loads.items()) + "。")
    if history:
        lines.append(f'最近变更：{history[-1]["message"]}')
    if done and len(done) == len(tasks):
        lines.append("本方案任务已全部完成。")
    else:
        lines.append("请各负责人完成后回执行清单勾选，进度会自动汇总。")
    return {"title": f'{plan["title"]} · 执行进展', "updated_at": last_at, "text": "\n".join(lines)}
