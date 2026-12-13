import argparse
import json
from dataclasses import dataclass

from .agentarts import AgentArts, AgentArtsError, workflow_inputs
from .case import SAMPLES
from .changes import ChangeError, ClarificationNeeded
from .planner import baseline
from .service import Project


@dataclass(frozen=True)
class Case:
    key: str
    name: str
    message: str
    updates: dict | None
    plan_id: str = ""
    hours: int = 0


CASES = (
    Case("capacity", "场地限额缩水", SAMPLES[0]["text"], {"room_capacity": 80}, "hybrid", 9),
    Case("combined", "场地与主讲同时变更", SAMPLES[-1]["text"],
         {"room_capacity": 80, "host_slots": 0, "backup_host_ready": True}, "hybrid+backup_host", 9),
    Case("deadline", "准备截止提前", SAMPLES[3]["text"], {"deadline_hours": 8}, "digital", 7),
    Case("question", "疑问消息", "主场地最多容纳80人，对吗？", None),
    Case("conflict", "互相冲突的消息", "主场地限额80人。主场地限额120人。", None),
)


def check_case(project, case):
    result = {"id": case.key, "case": case.name, "passed": False}
    before = project.view()
    cloud = before["mode"] == "agentarts"
    try:
        preview = project.preview_change(case.message, before["revision"])
    except (AgentArtsError, ChangeError) as error:
        result["detail"] = str(error)
        if isinstance(error, (AgentArtsError, ClarificationNeeded)) and error.workflow_run:
            result["workflow_run"] = error.workflow_run
        if isinstance(error, AgentArtsError) or case.updates is not None or project.view() != before:
            return result
        if cloud and (not isinstance(error, ClarificationNeeded) or error.outcome != "clarify"
                      or not error.workflow_run.get("execution_id")):
            return dict(result, detail="缺少新版代码节点的澄清结果或云端运行编号。" + str(error))
        return dict(result, passed=True)
    result["updates"] = preview["updates"]
    for key in ("quotes", "workflow_run"):
        if key in preview:
            result[key] = preview[key]
    if case.updates is None:
        return dict(result, detail="应要求澄清，实际生成了可确认的变更。")
    if preview["updates"] != case.updates or project.view() != before:
        return dict(result, detail="识别字段与预期不一致，或预览改变了项目。")
    if cloud and (not preview.get("quotes") or not preview.get("workflow_run", {}).get("execution_id")):
        return dict(result, detail="缺少逐字段原文引文或云端运行编号。")
    applied = project.confirm_change(preview["draft_id"], before["revision"])
    if cloud and any(applied["history"][-1].get(key) != preview[key] for key in ("quotes", "workflow_run")):
        return dict(result, detail="确认后的变更记录未保留原复核依据。")
    plan = next((item for item in applied["plans"] if item["id"] == case.plan_id), None)
    if not plan or plan["status"] != "feasible" or plan["hours"] != case.hours:
        return dict(result, detail="预期方案未通过检查，或估算时长与预期不一致。")
    reviewed_plan = next((item for item in preview["feasible_plans"] if item["title"] == plan["title"]), None)
    if reviewed_plan is None:
        return dict(result, detail="确认后的方案缺少对应的复核结果。")
    approved = project.approve(case.plan_id, applied["revision"])
    return dict(result, passed=approved["execution"]["remaining_hours"] == case.hours,
                plan=plan["title"], hours=approved["execution"]["remaining_hours"], reviewed_plan=reviewed_plan)


def main():
    parser = argparse.ArgumentParser(description="用固定样例验收变更识别、复核与方案确认")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--agentarts", action="store_true", help="只验收已部署的 AgentArts 工作流")
    mode.add_argument("--debug-input", action="store_true", help="输出可填入 AgentArts 调试界面的样例输入")
    parser.add_argument("--case", choices=[case.key for case in CASES], help="选择单个样例")
    arguments = parser.parse_args()
    cases = [case for case in CASES if arguments.case is None or case.key == arguments.case]
    if arguments.debug_input:
        case = cases[0] if arguments.case else next(case for case in CASES if case.key == "combined")
        print(json.dumps(workflow_inputs(case.message, baseline()), ensure_ascii=False, indent=2))
        return 0
    provider = None
    if arguments.agentarts:
        try:
            provider = AgentArts.from_environment()
        except ValueError as error:
            parser.error(str(error))
        if provider is None:
            parser.error("请先配置已部署工作流的 AGENTARTS_INVOCATION_URL 和 AGENTARTS_API_KEY。")
    results = [check_case(Project(extract=provider.propose, mode="agentarts") if provider else Project(), case)
               for case in cases]
    passed = sum(item["passed"] for item in results)
    print(json.dumps({"mode": "agentarts" if provider else "local", "passed": passed,
                      "total": len(results), "cases": results}, ensure_ascii=False, indent=2))
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
