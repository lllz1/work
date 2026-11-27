import json
import tempfile
import unittest
from pathlib import Path

from app.report import report_html
from app.service import Project
from test_project import send_http
from test_replanning import lookup


def scenario(project, updates, revision, *, apply=False, note=None):
    action = "apply" if apply else "preview"
    status, _, body = send_http(project, "/api/scenario/" + action,
                                {"revision": revision, "updates": updates, "note": note})
    return status, json.loads(body)


class ScenarioTests(unittest.TestCase):
    def test_preview_and_commit_with_active_progress(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "state.json"
            project = Project(path)
            project.add_change("已报名150人。", 0)
            project.approve("original", 1)
            project.update_task("venue", True, 2)
            current = project.update_task("host", True, 3)
            saved = path.read_bytes()
            updates = {"deadline_hours": 9, "attendees": 150}
            status, forecast = scenario(project, updates, 4)
            self.assertEqual(status, 200)
            self.assertEqual(forecast["revision"], 4)
            self.assertEqual(forecast["updates"], {"deadline_hours": 9})
            plan = lookup(forecast, "original")
            self.assertEqual((plan["hours"], plan["slack_hours"], plan["status"]), (9, 0, "feasible"))
            self.assertEqual([task["id"] for task in plan["tasks"] if task["done"]], ["venue", "host"])
            self.assertEqual(project.view(), current)
            self.assertEqual(path.read_bytes(), saved)
            status, result = scenario(project, forecast["updates"], 4, apply=True, note=" 筹备群 <时间确认> ")
            self.assertEqual(status, 200)
            for key in ("plans", "affected", "impact_baseline"):
                self.assertEqual(forecast[key], result[key])
            self.assertEqual(result["previous_plans"], [current["active_plan"]])
            self.assertIsNone(result["active_plan"])
            self.assertEqual(result["history"][-1], {"id": "change-5", "message": "筹备群 <时间确认>",
                             "before": {"deadline_hours": 48}, "updates": {"deadline_hours": 9}, "source": "scenario"})
            self.assertEqual(json.loads(send_http(Project(path), "/api/state")[2]), result)
            report = report_html(result)
            self.assertIn("推演确认依据", report)
            self.assertIn("筹备群 &lt;时间确认&gt;", report)
            self.assertIn("刚好到期", report)

    def test_stale_preview_and_double_submit_preserve_project(self):
        project = Project()
        project.add_change("已报名150人。", 0)
        project.approve("original", 1)
        updates = {"deadline_hours": 8}
        self.assertEqual(scenario(project, updates, 2)[0], 200)
        changed = project.update_task("venue", True, 2)
        self.assertEqual(scenario(project, updates, 2)[0], 409)
        self.assertEqual(scenario(project, updates, 2, apply=True, note="排期表")[0], 409)
        self.assertEqual(project.view(), changed)
        self.assertEqual(scenario(project, updates, 3, apply=True, note="排期表")[0], 200)
        self.assertEqual(scenario(project, updates, 3, apply=True, note="排期表")[0], 409)
        self.assertEqual(len(project.view()["previous_plans"]), 1)

    def test_invalid_assumptions_and_unconfirmed_apply_are_atomic(self):
        project = Project()
        initial = project.view()
        for invalid in ({}, {"room_capacity": 200}, {"stream_ready": 1}, {"room_capacity": False},
                        {"room_capacity": -1}, {"room_capacity": 1000001}, {"host_slots": 0, "other": 3}):
            with self.subTest(updates=invalid):
                self.assertEqual(scenario(project, invalid, 0)[0], 422)
        for note in (None, "  ", "事" * 401):
            self.assertEqual(scenario(project, {"host_slots": 1}, 0, apply=True, note=note)[0], 422)
        self.assertEqual(project.view(), initial)

    def test_combined_options_can_appear_and_disappear(self):
        project = Project()
        updates = {"room_capacity": 80, "host_slots": 0, "backup_host_ready": True}
        _, forecast = scenario(project, updates, 0)
        self.assertEqual(lookup(forecast, "hybrid+backup_host")["status"], "feasible")
        self.assertFalse(any(plan["id"].endswith("+backup_host") for plan in project.view()["plans"]))
        _, applied = scenario(project, updates, 0, apply=True, note="场务和主讲双方已确认")
        _, forecast = scenario(project, {"host_slots": 1, "backup_host_ready": None}, applied["revision"])
        self.assertFalse(any(plan["id"].endswith("+backup_host") for plan in forecast["plans"]))
        self.assertEqual(lookup(forecast, "hybrid")["status"], "feasible")
        self.assertTrue(project.view()["facts"]["backup_host_ready"])

    def test_no_seats_blocks_hybrid_even_with_sufficient_online_capacity(self):
        project = Project()
        updates = {"room_capacity": 0, "online_capacity": 200, "host_slots": 0, "backup_host_ready": True}
        _, forecast = scenario(project, updates, 0)
        for key in ("hybrid", "hybrid+backup_host"):
            plan = lookup(forecast, key)
            self.assertEqual(plan["status"], "blocked")
            self.assertTrue(any(check["status"] == "fail" and check["fields"] == ["room_capacity"]
                                for check in plan["checks"]))

    def test_deadline_and_resource_constraints_are_independent(self):
        project = Project()
        _, result = scenario(project, {"room_capacity": 80, "host_slots": 1, "deadline_hours": 9}, 0)
        self.assertEqual((lookup(result, "hybrid")["status"], lookup(result, "hybrid")["slack_hours"]), ("feasible", 0))
        self.assertEqual(lookup(result, "split")["status"], "blocked")
        _, tighter = scenario(project, {"room_capacity": 80, "deadline_hours": 8}, 0)
        self.assertEqual((lookup(tighter, "hybrid")["status"], lookup(tighter, "hybrid")["slack_hours"]), ("blocked", -1))
