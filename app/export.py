"""Export the approved execution checklist as a spreadsheet-friendly CSV."""

import csv
import io


STATUS_LABELS = {"ready": "现在可做", "waiting": "等待前置", "queued": "同组排队", "done": "已完成"}


def execution_csv(state):
    plan = state.get("active_plan")
    board = state.get("execution")
    if plan is None or board is None:
        return None
    titles = {task["id"]: task["title"] for task in plan["tasks"]}
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["方案", "修订", "任务", "负责人", "状态", "开始小时", "完成小时", "可延后小时",
                     "关键任务", "立即启动", "等待事项", "完成时间", "阻塞说明"])
    for task in plan["tasks"]:
        row = board["tasks"][task["id"]]
        done = task["done"]
        blocker = task.get("blocker", {}).get("note", "")
        waiting = "、".join(titles[key] for key in row["waiting_for"])
        if done:
            completed = task.get("completed_at") or ("沿用上次完成" if task.get("carried_from") else "")
            status = "沿用完成" if task.get("carried_from") else STATUS_LABELS["done"]
            values = [status, "", "", "", "", "", "", completed, ""]
        else:
            delay = "不可延后" if row["float_hours"] == 0 else row["float_hours"]
            status = "已阻塞" if row["blocked"] else STATUS_LABELS[row["status"]]
            values = [status, row["start"], row["finish"], delay,
                      "是" if row["float_hours"] == 0 else "否", "是" if row["start_now"] else "否",
                      waiting, "", blocker]
        writer.writerow([plan["title"], state["revision"], task["title"], task["owner"], *values])
    return "\ufeff" + buffer.getvalue()
