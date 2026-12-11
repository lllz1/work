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
    name: str
    message: str
    updates: dict | None
    plan_id: str = ""
    hours: int = 0


CASES = (
    Case("场地限额缩水", SAMPLES[0]["text"], {"room_capacity": 80}, "hybrid", 9),
    Case("场地与主讲同时变更", SAMPLES[-1]["text"],
         {"room_capacity": 80, "host_slots": 0, "backup_host_ready": True}, "hybrid+backup_host", 9),
    Case("准备截止提前", SAMPLES[3]["text"], {"deadline_hours": 8}, "digital", 7),
    Case("疑问消息", "主场地最多容纳80人，对吗？", None),
    Case("互相冲突的消息", "主场地限额80人。主场地限额120人。", None),
)


def check_case(project, case):
    result = {"case": case.name, "passed": False}
    before = project.view()
    try:
        preview = project.preview_change(case.message, before["revision"])
    except AgentArtsError as error:
        return dict(result, detail=str(error))
    except ChangeError as error:
        clarified = before["mode"] == "local" or isinstance(error, ClarificationNeeded)
        return dict(result, passed=case.updates is None and clarified and project.view() == before, detail=str(error))
    if case.updates is None:
        return dict(result, detail="应要求澄清，实际生成了可确认的变更。")
    if preview["updates"] != case.updates or project.view() != before:
        return dict(result, detail="识别字段与预期不一致，或预览改变了项目。", updates=preview["updates"])
    applied = project.confirm_change(preview["draft_id"], before["revision"])
    plan = next((item for item in applied["plans"] if item["id"] == case.plan_id), None)
    if not plan or plan["status"] != "feasible" or plan["hours"] != case.hours:
        return dict(result, detail="预期方案未通过检查，或估算时长与预期不一致。", updates=preview["updates"])
    approved = project.approve(case.plan_id, applied["revision"])
    return dict(result, passed=approved["execution"]["remaining_hours"] == case.hours,
                updates=preview["updates"], plan=plan["title"], hours=approved["execution"]["remaining_hours"])


def main():
    parser = argparse.ArgumentParser(description="用固定样例验收变更识别、复核与方案确认")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--agentarts", action="store_true", help="只验收已部署的 AgentArts 工作流")
    mode.add_argument("--debug-input", action="store_true", help="输出可填入 AgentArts 调试界面的样例输入")
    arguments = parser.parse_args()
    if arguments.debug_input:
        print(json.dumps(workflow_inputs(CASES[1].message, baseline()), ensure_ascii=False, indent=2))
        return 0
    provider = None
    if arguments.agentarts:
        try:
            provider = AgentArts.from_environment()
        except ValueError as error:
            parser.error(str(error))
        if provider is None:
            parser.error("请先配置已部署工作流的 AGENTARTS_INVOCATION_URL 和 AGENTARTS_API_KEY。")
    results = [check_case(Project(extract=provider.extract, mode="agentarts") if provider else Project(), item)
               for item in CASES]
    passed = sum(item["passed"] for item in results)
    print(json.dumps({"mode": "agentarts" if provider else "local", "passed": passed,
                      "total": len(results), "cases": results}, ensure_ascii=False, indent=2))
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
