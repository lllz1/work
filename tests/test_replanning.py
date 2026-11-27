import json
import tempfile
import unittest
from pathlib import Path

from app.case import SAMPLES
from app.changes import ChangeError
from app.service import ConflictError, Project
from app.report import report_html
from test_project import plan_status, send_http


def lookup(view, plan_id):
    return next(plan for plan in view["plans"] if plan["id"] == plan_id)


class EvidenceImportTests(unittest.TestCase):
    csv = '\ufeff字段,值,依据\r\n主场地观众限额,80人,"场务,确认单"\r\n主讲人可讲场次,1,档期表\r\n'

    def test_preview_apply_and_reload_from_http(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "state.json"
            project = Project(path)
            payload = {"filename": "活动登记.csv", "content": self.csv, "revision": 0}
            status, _, body = send_http(project, "/api/import/preview", payload)
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)["rows"][0], {
                "key": "room_capacity", "before": 200, "value": 80, "line": 2, "note": "场务,确认单"})
            self.assertFalse(path.exists())
            status, _, _ = send_http(project, "/api/import", payload)
            self.assertEqual(status, 200)
            restored = Project(path).view()
            self.assertEqual(plan_status(restored, "hybrid"), "feasible")
            self.assertEqual(plan_status(restored, "split"), "blocked")
            self.assertEqual(restored["history"][0]["evidence"]["host_slots"]["line"], 3)
            self.assertEqual(restored["history"][0]["source"], "csv")
            self.assertEqual(send_http(project, "/api/import", payload)[0], 409)
            self.assertEqual(len(project.view()["history"]), 1)

    def test_invalid_csv_does_not_apply_partial_changes(self):
        for extra in ("主场地观众限额,60,重复", "人数总计,12,字段未知", "直播设备和人员可用,或许,未核实",
                      "距准备截止,-1,已超时", "报名人数,50,", '报名人数,12,"未闭合引号'):
            with self.subTest(extra=extra):
                project = Project()
                with self.assertRaises(ChangeError):
                    project.import_csv("活动.csv", self.csv + extra, 0, preview=False)
                self.assertEqual(project.view()["facts"]["room_capacity"], 200)
                self.assertEqual(project.view()["revision"], 0)

    def test_preview_cannot_overwrite_a_later_change(self):
        project = Project()
        draft = project.import_csv("活动.csv", self.csv, 0, preview=True)
        project.add_change("备用场地已确认。", 0)
        with self.assertRaises(ConflictError):
            project.import_csv("活动.csv", self.csv, draft["revision"], preview=False)

    def test_downloadable_template_is_accepted(self):
        project = Project()
        status, _, content = send_http(project, "/facts-template.csv")
        self.assertEqual(status, 200)
        preview = project.import_csv("模板.csv", content.decode("utf-8"), 0, preview=True)
        self.assertEqual(len(preview["rows"]), len(project.view()["catalog"]))

    def test_offline_report_retains_evidence_and_escapes_imported_text(self):
        project = Project()
        project.import_csv("记录.csv", "字段,值,依据\n主场地观众限额,80,<script>ignored</script>", 0, preview=False)
        project.approve("hybrid", 1)
        status, _, body = send_http(project, "/report.html")
        self.assertEqual(status, 200)
        report = body.decode("utf-8")
        self.assertIn("&lt;script&gt;ignored&lt;/script&gt;", report)
        self.assertNotIn("<script>", report)
        self.assertIn('href="#change-1"', report)
        self.assertIn("执行清单 · 现场加线上直播", report)
        self.assertEqual(report, report_html(project.view()))


class ReplanningTests(unittest.TestCase):
    def test_an_extra_session_reopens_a_completed_speaker_briefing(self):
        project = Project()
        project.import_csv("时段.csv", "字段,值,依据\n主场地观众限额,80,登记\n主讲人可讲场次,3,档期\n主场地剩余场次,3,预约", 0, preview=False)
        project.approve("split", 1)
        project.update_task("venue", True, 2)
        project.update_task("host", True, 3)
        view = project.add_change("已报名200人。", 4)
        self.assertEqual(plan_status(view, "split"), "feasible")
        self.assertFalse(any(task["done"] for task in lookup(view, "split")["tasks"]))
        impacts = {task["id"]: task["fields"] for task in view["affected"]}
        self.assertIn("attendees", impacts["host"])
        self.assertIn("attendees", impacts["venue"])

    def test_change_from_old_capacity_uses_final_value(self):
        view = Project().add_change("主场地从200人降到80人。", 0)
        self.assertEqual(view["facts"]["room_capacity"], 80)

    def test_reuse_changes_deadline_feasibility_and_reopen_updates_estimate(self):
        project = Project()
        project.add_change("已报名150人。", 0)
        project.approve("original", 1)
        project.update_task("venue", True, 2)
        project.update_task("host", True, 3)
        view = project.add_change("只剩9小时完成准备。", 4)
        candidate = lookup(view, "original")
        self.assertEqual((candidate["hours"], candidate["status"]), (9, "feasible"))
        view = project.approve("original", 5)
        tasks = {task["id"]: task for task in view["active_plan"]["tasks"]}
        self.assertEqual(set(key for key, task in tasks.items() if task["done"]), {"venue", "host"})
        self.assertEqual(tasks["venue"]["carried_from"], 2)
        self.assertEqual(tasks["registration"]["start"], 0)
        view = project.update_task("venue", False, 6)
        self.assertEqual(view["active_plan"]["hours"], 11)
        self.assertEqual(plan_status(view, "original"), "blocked")

    def test_combined_change_keeps_only_matching_deliverables(self):
        project = Project()
        project.add_change(SAMPLES[0]["text"], 0)
        project.approve("hybrid", 1)
        project.update_task("venue", True, 2)
        project.update_task("host", True, 3)
        view = project.add_change("原主讲人退出，替补主讲已确认。", 4)
        self.assertEqual(plan_status(view, "hybrid"), "blocked")
        self.assertEqual(plan_status(view, "hybrid+backup_host"), "feasible")
        self.assertEqual(plan_status(view, "backup_room+backup_host"), "pending")
        view = project.approve("hybrid+backup_host", 5)
        tasks = {task["id"]: task for task in view["active_plan"]["tasks"]}
        self.assertTrue(tasks["venue"]["done"])
        self.assertFalse(tasks["host"]["done"])
        self.assertFalse(tasks["registration"]["done"])

    def test_reuse_requires_equivalent_predecessors_and_unchanged_inputs(self):
        project = Project()
        project.add_change(SAMPLES[0]["text"], 0)
        project.approve("split", 1)
        for revision, key in enumerate(("venue", "host", "registration", "notice"), 2):
            project.update_task(key, True, revision)
        view = project.add_change("主场地最多容纳90人。", 6)
        tasks = lookup(view, "split")["tasks"]
        self.assertEqual([task["id"] for task in tasks if task["done"]], ["host"])
        self.assertFalse(any(task["done"] for task in lookup(view, "hybrid")["tasks"]))

    def test_combined_plans_require_evidence_for_both_resources(self):
        project = Project()
        view = project.add_change("主场地最多容纳80人。原主讲人退出。", 0)
        self.assertEqual(plan_status(view, "hybrid+backup_host"), "pending")
        with self.assertRaises(ConflictError):
            project.approve("hybrid+backup_host", 1)
        view = project.add_change("备用场地已确认。替补主讲已确认。直播设备不可用。", 1)
        self.assertEqual(plan_status(view, "backup_room+backup_host"), "feasible")
        self.assertEqual(plan_status(view, "hybrid+backup_host"), "blocked")
