import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from app.agentarts import AgentArts, workflow_inputs
from app.agentarts_node import main as validate_workflow_node
from app.case import SAMPLES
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
            self.assertIn({"title": "现场加线上直播并启用替补主讲", "hours": 9}, draft["feasible_plans"])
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

        def open_fixture(request, timeout):
            inputs = json.loads(request.data)["inputs"]
            model = {"updates": {"room_capacity": 80}, "evidence": {"room_capacity": "最多容纳80人"}}
            result = validate_workflow_node(dict(inputs, model_result=json.dumps(model, ensure_ascii=False)))
            return workflow_stream(json.loads(result["change_json"]))

        provider.opener = SimpleNamespace(open=open_fixture)
        project = Project(extract=provider.extract, mode="agentarts")
        preview = project.preview_change(SAMPLES[0]["text"], 0)
        self.assertEqual(preview["updates"], {"room_capacity": 80})
        self.assertEqual(preview["source"], "agentarts")
        self.assertEqual(project.view()["revision"], 0)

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
                self.assertTrue(output["question"])
