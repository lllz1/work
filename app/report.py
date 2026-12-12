"""Export a self-contained planning report for sharing or offline inspection."""
import argparse
import html
from pathlib import Path

from .case import SAMPLES
from .service import Project, StateError


def text(value):
    return html.escape(str(value))


def display_value(value, unit):
    if value is None:
        return "待确认"
    if isinstance(value, bool):
        return "是" if value else "否"
    return f"{value} {unit}" if unit else str(value)


def log_action(entry):
    return {"done": "完成", "undone": "撤销完成", "block": "报告阻塞", "unblock": "解除阻塞"}.get(
        entry.get("action"), "完成" if entry.get("done") else "撤销完成")


def sentence_text(value):
    return value.rstrip("。；;！？!? ")


def version_note(state):
    return f' · v{state["version"]}' if state.get("version") else ""


def report_html(state):
    statuses = {"feasible": "可执行", "pending": "待补证", "blocked": "未通过"}
    source_labels = {"local": "本地规则", "agentarts": "AgentArts 工作流", "csv": "CSV 导入", "scenario": "推演确认依据"}
    page = ['<!doctype html><html lang="zh-CN"><meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
            '<title>项目应变简报</title><style>',
            'body{max-width:58rem;margin:auto;padding:2rem 1rem;font:16px/1.6 system-ui,sans-serif;color:#19332c}',
            'h1,h2{line-height:1.3}h2{margin-top:2rem}details,article{border-top:1px solid #cbdbd3;padding:.6rem 0}',
            'summary{cursor:pointer}p{margin:.45rem 0}.source{color:#52655e}li{margin:.3rem 0}',
            '.workflow-reference{color:#52655e;font-size:.9rem;overflow-wrap:anywhere}',
            '.tl{margin:.7rem 0}.tl-row{display:flex;gap:.6rem;align-items:center;margin:.32rem 0}',
            '.tl-owner{flex:none;width:4.5em;font-size:.85rem;color:#52655e}',
            '.tl-track{position:relative;flex:1;height:1.5rem;background:#f1f5f3;border-radius:4px}',
            '.tl-axis .tl-track{height:1rem;background:none}',
            '.tl-tick{position:absolute;top:0;transform:translateX(-50%);font-size:.7rem;color:#52655e}',
            '.tl-bar{position:absolute;top:3px;bottom:3px;padding:0 3px;border-radius:3px;background:#2f7d6a;color:#fff;',
            'font-size:.7rem;line-height:1.35rem;white-space:nowrap;overflow:hidden}',
            '.tl-bar.critical{background:#9a5b16}',
            'pre.notice{white-space:pre-wrap;font:inherit;margin:.4rem 0;padding:.6rem;background:#f6f9f8;border-radius:5px}',
            '@media print{details>ul{display:block}} </style><main>',
            f'<h1>{text(state["title"])} · 应变简报</h1>',
            f'<p>项目修订 {state["revision"]}{version_note(state)} · 分析基准为{text(state["impact_baseline"])}。</p>',
            '<h2>条件与依据</h2>']
    if not state["history"]:
        page.append('<p>当前采用原始活动资料。</p>')
    for number, change in enumerate(state["history"], 1):
        source = source_labels.get(change.get("source"))
        origin = f" · {source}" if source else ""
        page.append(f'<article id="{text(change["id"])}"><b>变更 {number}{origin} · {text(change["message"])}</b>')
        run = change.get("workflow_run", {})
        details = []
        if run.get("execution_id"):
            details.append(f'运行编号 {run["execution_id"]}')
        if "duration_ms" in run:
            details.append(f'云端耗时 {run["duration_ms"]} 毫秒')
        if details:
            page.append(f'<p class="workflow-reference">{text(" · ".join(details))}</p>')
        page.append('<ul>')
        for key, value in change["updates"].items():
            spec = state["catalog"][key]
            before = display_value(change["before"][key], spec["unit"])
            detail = f'{before} → {display_value(value, spec["unit"])}'
            row = change.get("evidence", {}).get(key)
            if row:
                detail += f'（第 {row["line"]} 行 · {row["note"]}）'
            quote = change.get("quotes", {}).get(key)
            if quote:
                detail += f' · 原文「{quote}」'
            page.append(f'<li>{text(spec["label"])} · {text(detail)}</li>')
        page.append('</ul></article>')
    page.append('<h2>受影响的任务</h2>')
    for task in state["affected"]:
        sources = [text(state["sources"][task["source"]]["label"])]
        for change_id in task["changes"]:
            sources.append(f'<a href="#{text(change_id)}">{text(change_id)}</a>')
        page.append(f'<p><b>{text(task["title"])}</b> · {text(task["owner"])} · {" / ".join(sources)}</p>')
    if not state["affected"]:
        page.append('<p>当前没有相对基准发生变化的任务。</p>')
    page.append('<h2>方案比较</h2>')
    labels = {"pass": "通过", "fail": "未通过", "unknown": "待确认"}
    operators = {"lt": "&lt;", "eq": "=", "gte": "≥", "lte": "≤"}
    for plan in state["plans"]:
        slack = plan["slack_hours"]
        margin = f"富余 {slack} 小时" if slack > 0 else f"超时 {-slack} 小时" if slack < 0 else "刚好到期"
        page.append(f'<details><summary><b>{text(plan["title"])}</b> · {statuses[plan["status"]]} · 准备 {plan["hours"]} 小时 · {margin}</summary>')
        page.append(f'<p>{text(plan["approach"])}</p><ul>')
        for check in plan["checks"]:
            numeric = ""
            if type(check.get("left")) is int:
                numeric = f'（{check["left"]} {operators[check["operator"]]} {check["right"]}）'
            page.append(f'<li>{labels[check["status"]]} · {text(check["label"])}{numeric}</li>')
        page.append('</ul></details>')
    active = state["active_plan"]
    if active:
        board = state["execution"]
        titles = {task["id"]: task["title"] for task in active["tasks"]}
        labels = {"ready": "现在可做", "queued": "同组排队", "waiting": "等待前置", "done": "已完成"}
        page.append(f'<h2>执行清单 · {text(active["title"])}</h2>')
        page.append(f'<p>已完成 {board["completed_count"]} / {len(titles)} 项。现在可做 {board["ready_count"]} 项。'
                    f'按未完成任务的完整工时估算，还需 {board["remaining_hours"]} 小时。</p>')
        if board.get("deadline_hours") is not None:
            margin = board["deadline_margin_hours"]
            margin_text = f"富余 {margin} 小时" if margin >= 0 else f"超时 {-margin} 小时"
            page.append(f'<p>距准备截止 {board["deadline_hours"]} 小时，当前排程{margin_text}。</p>')
        if board.get("start_now"):
            urgent = "、".join(text(titles[key]) for key in board["start_now"])
            page.append(f'<p><b>需立即启动：</b>{urgent}。</p>')
        blocked = [task for task in active["tasks"] if not task["done"] and task.get("blocker")]
        if blocked:
            page.append('<p><b>当前阻塞：</b>' + "；".join(
                f'{text(task["title"])}（{text(task["owner"])}）：'
                f'{text(sentence_text(task["blocker"]["note"]))}'
                for task in blocked) + '。</p>')
        page.append('<ol>')
        for task in active["tasks"]:
            row = board["tasks"][task["id"]]
            status = "沿用完成" if task.get("carried_from") else "已阻塞" if task.get("blocker") and not task["done"] \
                else labels[row["status"]]
            details = [task["title"], task["owner"], status]
            if not task["done"]:
                details.append(f'从现在起第 {row["start"]}–{row["finish"]} 小时')
                details.append("关键任务，不可延后" if row["float_hours"] == 0 else f'可延后 {row["float_hours"]} 小时')
            if row["waiting_for"]:
                details.append("等待" + "、".join(titles[key] for key in row["waiting_for"]))
            earlier = row["owner_after"]
            if earlier and earlier not in row["waiting_for"]:
                details.append(f'同组先做「{titles[earlier]}」')
            if task.get("blocker") and not task["done"]:
                details.append("阻塞：" + task["blocker"]["note"])
            page.append('<li>' + ' · '.join(text(part) for part in details) + '</li>')
        page.append('</ol>')
        timeline = board["timeline"]
        if timeline["span_hours"] and any(lane["tasks"] for lane in timeline["lanes"]):
            span = timeline["span_hours"]
            step = next((value for value in (1, 2, 3, 4, 6, 8, 12, 24) if span / value <= 6), max(1, (span + 5) // 6))
            page.append('<h2>排程时间线</h2><div class="tl">')
            page.append('<div class="tl-row tl-axis"><span class="tl-owner"></span><div class="tl-track">')
            hour = 0
            while hour <= span:
                page.append(f'<span class="tl-tick" style="left:{hour / span * 100:.2f}%">{hour}h</span>')
                hour += step
            if hour - step != span:
                page.append(f'<span class="tl-tick" style="left:100%">{span}h</span>')
            page.append('</div></div>')
            for lane in timeline["lanes"]:
                page.append(f'<div class="tl-row"><span class="tl-owner">{text(lane["owner"])}</span><div class="tl-track">')
                for task in lane["tasks"]:
                    left = task["start"] / span * 100
                    width = (task["finish"] - task["start"]) / span * 100
                    critical = " critical" if task["critical"] else ""
                    page.append(
                        f'<span class="tl-bar{critical}" style="left:{left:.2f}%;width:{width:.2f}%" '
                        f'title="{text(task["title"])} 第 {task["start"]}–{task["finish"]} 小时">'
                        f'{text(task["title"])}</span>')
                page.append('</div></div>')
            page.append('</div>')
        if state.get("digest"):
            page.append('<h2>执行进展摘要</h2>')
            page.append(f'<pre class="notice">{text(state["digest"]["text"])}</pre>')
        if state.get("notices"):
            page.append('<h2>分组通知</h2>')
            for notice in state["notices"]:
                page.append(f'<details><summary><b>{text(notice["title"])}</b></summary>'
                            f'<pre class="notice">{text(notice["text"])}</pre></details>')
    if state.get("task_log"):
        page.append('<h2>执行记录</h2><ul>')
        for entry in state["task_log"]:
            detail = f'{text(entry["at"])} · {text(entry["owner"])} · ' \
                     f'{text(entry["title"])} · {log_action(entry)}'
            if entry.get("note"):
                detail += f' · {text(entry["note"])}'
            page.append(f'<li>{detail}</li>')
        page.append('</ul>')
    page.append('</main></html>')
    return "\n".join(page)


def main():
    parser = argparse.ArgumentParser(description="从保存的项目进度或内置样例生成离线 HTML 简报")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--state", type=Path, help="已有的项目状态文件")
    source.add_argument("--sample", action="store_true", help="演示场地和主讲同时变更")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.state and not args.state.is_file():
        parser.error("找不到项目状态文件。")
    if args.output.exists():
        parser.error("输出文件已存在，请换一个文件名。")
    try:
        project = Project(args.state)
    except StateError as error:
        parser.error(str(error))
    if args.sample:
        view = project.add_change(SAMPLES[-1]["text"], 0)
        view = project.approve("hybrid+backup_host", view["revision"])
        view = project.update_task("venue", True, view["revision"])
        project.update_blocker("stream", True, "直播设备尚未送达，等待设备组确认。", view["revision"])
    with args.output.open("x", encoding="utf-8") as file:
        file.write(report_html(project.view()))
    print(args.output)


if __name__ == "__main__":
    main()
