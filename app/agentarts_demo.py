import argparse
import json
import sys
import webbrowser
import warnings
from datetime import datetime
from getpass import GetPassWarning, getpass
from pathlib import Path
from tempfile import mkdtemp

from . import __version__
from .agentarts import AgentArts
from .evaluate import CASES, Case, check_case
from .report import report_html
from .server import make_server
from .service import Project


ROOT = Path(__file__).resolve().parent.parent
DEADLINE_AFTER_STREAM = Case("replan", "完成联调后截止提前", "截止提前，只剩7小时完成准备。",
                             {"deadline_hours": 7}, "hybrid", 7)


def verify_workflow(provider):
    def new_project():
        return Project(extract=provider.propose, mode="agentarts")

    project = new_project()
    result = {"version": __version__, "mode": "agentarts", "passed": False,
              "recorded_at": datetime.now().astimezone().isoformat(timespec="seconds"),
              "expected_cases": len(CASES), "cases": []}
    for index, case in enumerate(CASES):
        checked = check_case(project if index == 0 else new_project(), case)
        result["cases"].append(checked)
        if not checked["passed"]:
            return result, None

    capacity_state = project.view()
    completed = project.update_task("stream", True, capacity_state["revision"])
    replanned = check_case(project, DEADLINE_AFTER_STREAM)
    result["replanning"] = replanned
    if not replanned["passed"]:
        return result, None

    final = project.view()
    carried = [task["title"] for task in final["active_plan"]["tasks"] if task.get("carried_from")]
    replanned.update({"before_completion_hours": capacity_state["execution"]["remaining_hours"],
                      "after_completion_hours": completed["execution"]["remaining_hours"],
                      "reused_tasks": carried, "deadline_margin_hours": final["execution"]["deadline_margin_hours"]})
    if (replanned["after_completion_hours"] != 7 or carried != ["完成直播联调"]
            or replanned["reviewed_plan"]["reusable_tasks"] != carried
            or replanned["reviewed_plan"]["slack_hours"] != 0 or replanned["deadline_margin_hours"] != 0):
        replanned.update(passed=False, detail="截止提前后的预览、任务沿用或截止余量与录屏脚本不符。")
        return result, None
    result["passed"] = True
    return result, final


def read_provider():
    provider = AgentArts.from_environment()
    if provider is not None:
        return provider
    if not sys.stdin.isatty():
        raise ValueError("请在本机终端启动演示，或在当前进程配置已部署工作流的调用路径和 API Key。")
    endpoint = input("已部署 AgentArts 工作流的 HTTPS 调用路径：").strip()
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            key = getpass("AgentArts 运行时 API Key（输入不回显）：").strip()
    except GetPassWarning as error:
        raise ValueError("当前终端无法隐藏密钥输入，请从本机控制台运行启动器。") from error
    if not endpoint or not key:
        raise ValueError("调用路径与 API Key 都需要填写。")
    return AgentArts(endpoint, key)


def main():
    parser = argparse.ArgumentParser(description="验收真实 AgentArts 调用并启动初赛演示")
    parser.add_argument("--check-only", action="store_true", help="保存验收结果后退出")
    parser.add_argument("--port", type=int, default=0, help="演示端口，默认自动选择本机空闲端口")
    args = parser.parse_args()
    try:
        provider = read_provider()
    except EOFError:
        parser.error("尚未收到调用配置，请在本机终端输入或设置进程环境变量。")
    except ValueError as error:
        parser.error(str(error))
    except KeyboardInterrupt:
        return 130

    print("正在通过已部署的工作流验收五条固定案例和连续应变流程…", flush=True)
    result, final = verify_workflow(provider)
    folder = ROOT / "data" / "agentarts-evidence"
    folder.mkdir(parents=True, exist_ok=True)
    target = Path(mkdtemp(prefix="run-", dir=folder))
    (target / "evaluation.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"验收记录 {target / 'evaluation.json'}")
    for case in result["cases"]:
        mark = "通过" if case["passed"] else case.get("detail", "未通过")
        print(f'{case["case"]} · {mark}')
    if replan := result.get("replanning"):
        mark = "通过" if replan["passed"] else replan.get("detail", "未通过")
        print(f'{replan["case"]} · {mark}')
    if not result["passed"]:
        return 1

    report = target / "demo-report.html"
    report.write_text(report_html(final), encoding="utf-8")
    print(f"演示简报 {report}", flush=True)
    if args.check_only:
        return 0

    project = Project(target / "recording-state.json", extract=provider.propose, mode="agentarts")
    with make_server(project, args.port) as server:
        url = f"http://127.0.0.1:{server.server_port}"
        print(f"录屏演示 {url}", flush=True)
        webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
