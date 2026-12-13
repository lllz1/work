import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from app.agentarts import AgentArts, workflow_inputs
from app.agentarts_node import main as validate_workflow_node
from app.case import SAMPLES
from app.evaluate import CASES, check_case
from app.planner import baseline
from app.service import Project
from test_project import send_http, workflow_stream


class ChangeReviewTests(unittest.TestCase):
    def test_preview_keeps_progress_and_confirmation_saves_the_preview_once(self):
        calls = []

        def extract(message, facts):
            calls.append((message, facts["room_capacity"]))
            return {"host_slots": 0, "backup_host_ready": True}

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "state.json"
            project = Project(path)
            project.add_change(SAMPLES[0]["text"], 0)
            project.approve("hybrid", 1)
            before = project.update_task("venue", True, 2)
            original = path.read_bytes()
            project = Project(path, extract=extract, mode="agentarts")
            status, _, body = send_http(project, "/api/changes/preview", {
                "message": "原主讲退出，替补主讲已确认。", "revision": before["revision"]})
            draft = json.loads(body)
            self.assertEqual(status, 200)
            self.assertEqual(draft["before"], {"host_slots": 2, "backup_host_ready": None})
            self.assertEqual(draft["archive_title"], "现场加线上直播")
            recommended = next(plan for plan in draft["feasible_plans"] if plan["title"] == "现场加线上直播并启用替补主讲")
            self.assertEqual(recommended["hours"], 9)
            self.assertEqual(project.view()["active_plan"], before["active_plan"])
            self.assertEqual(path.read_bytes(), original)

            payload = {"draft_id": draft["draft_id"], "revision": draft["revision"]}
            status, _, body = send_http(project, "/api/changes/apply", payload)
            self.assertEqual(status, 200)
            applied = json.loads(body)
            self.assertEqual(len(calls), 1)
            self.assertEqual(applied["facts"]["host_slots"], 0)
            self.assertEqual(applied["history"][-1]["source"], "agentarts")
            self.assertEqual(applied["previous_plans"][-1], before["active_plan"])
            self.assertIsNone(applied["active_plan"])
            self.assertEqual(send_http(project, "/api/changes/apply", payload)[0], 409)
            self.assertIn("AgentArts 工作流", send_http(project, "/report.html")[2].decode("utf-8"))

    def test_preview_shows_impact_and_progress_reuse_before_applying(self):
        project = Project()
        project.add_change(SAMPLES[0]["text"], 0)
        project.approve("hybrid", 1)
        before = project.update_task("stream", True, 2)

        draft = project.preview_change("截止提前，只剩7小时完成准备。", before["revision"])
        self.assertEqual(draft["impact_baseline"], "现场加线上直播")
        self.assertEqual(draft["affected_count"], len(draft["affected_tasks"]))
        affected = {task["id"]: task for task in draft["affected_tasks"]}
        self.assertIn("deadline_hours", affected["registration"]["fields"])
        self.assertNotIn("stream", affected)
        self.assertIn({"title": "现场加线上直播", "hours": 7, "slack_hours": 0,
                       "reusable_tasks": ["完成直播联调"]}, draft["feasible_plans"])
        self.assertEqual(project.view(), before)

        applied = project.confirm_change(draft["draft_id"], before["revision"])
        self.assertEqual(applied["affected"], draft["affected_tasks"])
        approved = project.approve("hybrid", applied["revision"])
        self.assertEqual(approved["execution"]["remaining_hours"], 7)
        carried = [task["title"] for task in approved["active_plan"]["tasks"] if "carried_from" in task]
        self.assertEqual(carried, ["完成直播联调"])

    def test_preview_expires_at_revision_change_or_server_restart(self):
        project = Project()
        preview = project.preview_change(SAMPLES[0]["text"], 0)
        project.approve("original", 0)
        for instance, revision in ((project, 0), (project, 1), (Project(), 0)):
            with self.subTest(revision=revision):
                payload = {"draft_id": preview["draft_id"], "revision": revision}
                self.assertEqual(send_http(instance, "/api/changes/apply", payload)[0], 409)
                self.assertEqual(instance.view()["facts"]["room_capacity"], 200)

    def test_question_is_not_treated_as_a_confirmed_limit(self):
        project = Project()
        status, _, _ = send_http(project, "/api/changes/preview", {
            "message": "主场地最多容纳80人，对吗？", "revision": 0})
        self.assertEqual(status, 422)
        self.assertEqual(project.view()["revision"], 0)
        preview = project.preview_change("主场地最多80人？主讲人只能讲一场。", 0)
        self.assertEqual(preview["updates"], {"host_slots": 1})

    def test_official_stream_fixture_uses_the_code_node_output(self):
        provider = AgentArts("https://agent.example/runtimes/review-fixture/invocations", "fixture-key")
        message = "主场地最多容纳80人<现场>。报名人数仍为160人。"
        calls = []

        def open_fixture(request, timeout):
            inputs = json.loads(request.data)["inputs"]
            calls.append(inputs["query"])
            model = {"updates": {"room_capacity": 80, "attendees": 160},
                     "evidence": {"room_capacity": "最多容纳80人<现场>", "attendees": "报名人数仍为160人"}}
            result = validate_workflow_node(dict(inputs, model_result=json.dumps(model, ensure_ascii=False)))
            return workflow_stream(json.loads(result["change_json"]), execution_id="exec_review_fixture",
                                   start_time=1697000000000, end_time=1697000000875)

        provider.opener = SimpleNamespace(open=open_fixture)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "state.json"
            project = Project(path, extract=provider.propose, mode="agentarts")
            status, _, body = send_http(project, "/api/changes/preview", {"message": message, "revision": 0})
            self.assertEqual(status, 200)
            preview = json.loads(body)
            self.assertEqual(preview["updates"], {"room_capacity": 80})
            self.assertEqual(preview["source"], "agentarts")
            self.assertEqual(preview["quotes"], {"room_capacity": "最多容纳80人<现场>"})
            self.assertEqual(preview["workflow_run"], {"execution_id": "exec_review_fixture", "duration_ms": 875})
            self.assertEqual(project.view()["revision"], 0)
            self.assertFalse(path.exists())

            status, _, body = send_http(project, "/api/changes/apply", {"draft_id": preview["draft_id"], "revision": 0})
            self.assertEqual(status, 200)
            history = json.loads(body)["history"][-1]
            self.assertEqual(calls, [message])
            self.assertEqual(history["quotes"], preview["quotes"])
            self.assertEqual(history["workflow_run"], preview["workflow_run"])
            restored = Project(path)
            self.assertEqual(restored.view()["history"][-1], history)
            report = send_http(restored, "/report.html")[2].decode("utf-8")
            self.assertIn("原文「最多容纳80人&lt;现场&gt;」", report)
            self.assertIn("运行编号 exec_review_fixture · 云端耗时 875 毫秒", report)

    def test_agentarts_invalid_output_and_clarification_do_not_write_progress(self):
        provider = AgentArts("https://agent.example/runtimes/review-fixture/invocations", "fixture-key")
        project = Project(extract=provider.propose, mode="agentarts")
        before = project.view()
        question = "请确认主场地最终限额。"
        message = "主场地最多容纳80人，对吗？"
        inputs = workflow_inputs(message, baseline())
        cases = (
            ({"updates": {}, "evidence": {}, "question": question}, 422, question),
            ({"updates": {"room_capacity": 80}, "evidence": {"room_capacity": "编造的引文"}}, 502, "校验失败"),
        )
        for model, expected_status, detail in cases:
            with self.subTest(status=expected_status):
                output = validate_workflow_node(dict(inputs, model_result=json.dumps(model, ensure_ascii=False)))
                provider.opener = SimpleNamespace(open=lambda request, timeout: workflow_stream(
                    json.loads(output["change_json"]), execution_id="exec_no_change"))
                status, _, body = send_http(project, "/api/changes/preview", {"message": message, "revision": 0})
                self.assertEqual(status, expected_status)
                failure = json.loads(body)
                self.assertIn(detail, failure["error"])
                self.assertEqual(failure["workflow_run"]["execution_id"], "exec_no_change")
                self.assertEqual(project.view(), before)

        provider.opener = SimpleNamespace(open=lambda request, timeout: workflow_stream(
            {"outcome": "ok", "updates": {"room_capacity": 80}, "evidence": {"room_capacity": "编造的引文"}}))
        self.assertEqual(send_http(project, "/api/changes/preview", {"message": message, "revision": 0})[0], 502)
        self.assertEqual(project.view(), before)

    def test_code_node_rejects_unsupported_values_and_nonmatching_excerpts(self):
        inputs = workflow_inputs(SAMPLES[0]["text"], baseline())
        for updates, evidence in (
            ({"room_capacity": True}, {"room_capacity": "最多容纳80人"}),
            ({"room_capacity": 80}, {"room_capacity": "已经可以进场"}),
            ({"unlisted": 80}, {"unlisted": "最多容纳80人"}),
        ):
            with self.subTest(updates=updates, evidence=evidence):
                model = json.dumps({"updates": updates, "evidence": evidence}, ensure_ascii=False)
                output = json.loads(validate_workflow_node(dict(inputs, model_result=model))["change_json"])
                self.assertEqual(output["updates"], {})
                self.assertEqual(output["outcome"], "invalid")
                self.assertIsNone(output["question"])

    def test_code_node_accepts_fenced_json_and_rejects_mixed_results(self):
        inputs = workflow_inputs(SAMPLES[0]["text"], baseline())
        model = {"updates": {"room_capacity": 80}, "evidence": {"room_capacity": "最多容纳80人"}, "question": None}
        fenced = "```json\n" + json.dumps(model, ensure_ascii=False, indent=2) + "\n```"
        valid = json.loads(validate_workflow_node(dict(inputs, model_result=fenced))["change_json"])
        self.assertEqual(valid, dict(model, outcome="ok"))
        mixed = json.dumps(dict(model, question="请确认容量。"), ensure_ascii=False)
        invalid = json.loads(validate_workflow_node(dict(inputs, model_result=mixed))["change_json"])
        self.assertEqual(invalid["issue"], "contract")

    def test_cloud_acceptance_requires_run_id_and_a_current_clarification(self):
        provider = AgentArts("https://agent.example/runtimes/review-fixture/invocations", "fixture-key")
        capacity, question = CASES[0], CASES[3]
        change = {"updates": {"room_capacity": 80}, "evidence": {"room_capacity": "最多容纳80人"}}
        clarification = {"updates": {}, "evidence": {}, "question": "请确认场地限额。"}
        for case, output, run, expected in (
            (capacity, change, {}, False),
            (capacity, change, {"execution_id": "exec_capacity"}, True),
            (question, clarification, {"execution_id": "exec_legacy_question"}, False),
            (question, dict(clarification, outcome="clarify"), {"execution_id": "exec_question"}, True),
        ):
            with self.subTest(case=case.key, output=output, run=run):
                provider.opener = SimpleNamespace(open=lambda request, timeout: workflow_stream(output, **run))
                result = check_case(Project(extract=provider.propose, mode="agentarts"), case)
                self.assertEqual(result["passed"], expected, result)
