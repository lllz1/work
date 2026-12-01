import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from app.planner import execution_board
from app.service import ConflictError, Project
from test_project import send_http


def approve_hybrid(project):
    project.add_change("主场地限额80人。", 0)
    return project.approve("hybrid", 1)


class ExecutionTests(unittest.TestCase):
    def test_independent_teams_and_critical_stream(self):
        project = Project()
        self.assertIsNone(project.view()["execution"])
        view = approve_hybrid(project)
        board = view["execution"]
        self.assertEqual((board["remaining_hours"], board["ready_count"]), (9, 3))
        self.assertEqual((board["deadline_hours"], board["deadline_margin_hours"]), (48, 39))
        self.assertEqual(board["start_now"], ["stream"])
        rows = board["tasks"]
        self.assertEqual({key for key, row in rows.items() if row["status"] == "ready"}, {"venue", "host", "stream"})
        self.assertEqual(rows["registration"]["waiting_for"], ["venue", "host", "stream"])
        self.assertEqual(rows["stream"]["float_hours"], 0)
        self.assertTrue(rows["stream"]["start_now"])
        self.assertEqual(rows["venue"]["float_hours"], 2)
        self.assertFalse(rows["venue"]["start_now"])
        self.assertEqual(rows["checkin"]["float_hours"], 1)
        self.assertEqual({key for key, row in rows.items() if row["float_hours"] == 0},
                         {"stream", "registration", "notice", "digital"})

    def test_owner_queue_is_advisory_but_dependencies_are_required(self):
        project = Project()
        approve_hybrid(project)
        for revision, key in enumerate(("venue", "host", "stream", "registration"), 2):
            view = project.update_task(key, True, revision)
        board = view["execution"]
        self.assertEqual((board["remaining_hours"], board["ready_count"]), (3, 2))
        self.assertEqual((board["deadline_margin_hours"], board["start_now"]), (45, ["notice"]))
        row = board["tasks"]["digital"]
        self.assertEqual((row["status"], row["owner_after"], row["waiting_for"]), ("queued", "notice", []))
        self.assertEqual((row["start"], row["finish"]), (2, 3))
        report = send_http(project, "/report.html")[2].decode("utf-8")
        self.assertIn("同组先做「重发活动通知」", report)
        self.assertIn("还需 3 小时", report)
        view = project.update_task("digital", True, view["revision"])
        self.assertEqual(view["execution"]["remaining_hours"], 2)
        self.assertEqual(view["execution"]["tasks"]["digital"]["status"], "done")
        with self.assertRaises(ConflictError):
            project.update_task("registration", False, view["revision"])

    def test_completion_undo_and_reset(self):
        project = Project()
        view = approve_hybrid(project)
        for task in view["active_plan"]["tasks"]:
            view = project.update_task(task["id"], True, view["revision"])
        board = view["execution"]
        self.assertEqual((board["remaining_hours"], board["ready_count"], board["completed_count"]), (0, 0, 7))
        self.assertTrue(all(row["float_hours"] is None for row in board["tasks"].values()))
        view = project.update_task("digital", False, view["revision"])
        self.assertEqual(view["execution"]["remaining_hours"], 1)
        self.assertEqual(view["execution"]["tasks"]["digital"]["status"], "ready")
        self.assertIsNone(project.reset(view["revision"])["execution"])

    def test_preview_archive_and_carried_progress(self):
        project = Project()
        approve_hybrid(project)
        current = project.update_task("stream", True, 2)
        self.assertEqual(current["execution"]["remaining_hours"], 7)
        project.scenario({"deadline_hours": 7}, 3, preview=True)
        self.assertEqual(project.view()["execution"], current["execution"])
        applied = project.scenario({"deadline_hours": 7}, 3, preview=False, note="排期已核实")
        self.assertIsNone(applied["execution"])
        view = project.approve("hybrid", 4)
        for key in ("remaining_hours", "completed_count", "ready_count", "tasks", "timeline", "start_now"):
            self.assertEqual(view["execution"][key], current["execution"][key])
        self.assertEqual((view["execution"]["deadline_hours"], view["execution"]["deadline_margin_hours"]), (7, 0))
        self.assertEqual(view["active_plan"]["tasks"][2]["carried_from"], 2)
        view = project.update_task("stream", False, 5)
        self.assertEqual(view["execution"]["remaining_hours"], 9)
        self.assertEqual(view["execution"]["deadline_margin_hours"], -2)

    def test_loads_prior_state_without_rewriting_it(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "state.json"
            project = Project(path)
            approve_hybrid(project)
            project.update_task("stream", True, 2)
            saved = path.read_bytes()
            self.assertNotIn("execution", json.loads(saved))
            restored = Project(path)
            state = json.loads(send_http(restored, "/api/state")[2])
            self.assertEqual(state["execution"]["remaining_hours"], 7)
            self.assertEqual(state["active_plan"]["hours"], 9)
            self.assertEqual(path.read_bytes(), saved)

    def test_uses_approved_durations_and_parallel_branches(self):
        tasks = [
            {"id": key, "owner": owner, "start": start, "finish": finish, "dependencies": deps, "done": False}
            for key, owner, start, finish, deps in (
                ("a", "甲", 0, 3, []), ("b", "乙", 0, 5, []),
                ("c", "甲", 3, 5, []), ("d", "丙", 5, 6, ["b", "c"]),
            )
        ]
        board = execution_board({"tasks": tasks})
        self.assertEqual(board["remaining_hours"], 6)
        self.assertTrue(all(row["float_hours"] == 0 for row in board["tasks"].values()))
        tasks[0]["done"] = True
        board = execution_board({"tasks": tasks})
        self.assertEqual(board["tasks"]["c"]["float_hours"], 3)
        self.assertEqual(board["tasks"]["c"]["status"], "ready")

    def test_timeline_groups_remaining_work_by_owner(self):
        project = Project()
        view = approve_hybrid(project)
        timeline = view["execution"]["timeline"]
        self.assertEqual(timeline["span_hours"], 9)
        self.assertEqual([lane["owner"] for lane in timeline["lanes"]],
                         ["场务组", "活动组", "技术组", "报名组", "宣传组"])
        self.assertEqual(timeline["lanes"][0]["tasks"], [
            {"id": "venue", "title": "确认场地和场次", "start": 0, "finish": 2,
             "critical": False, "blocked": False}])
        stream = timeline["lanes"][2]["tasks"][0]
        self.assertEqual((stream["start"], stream["finish"], stream["critical"]), (0, 4, True))
        view = project.update_task("venue", True, view["revision"])
        lane = view["execution"]["timeline"]["lanes"][0]
        self.assertEqual((lane["tasks"], lane["completed"]), ([], ["确认场地和场次"]))
        self.assertEqual(view["execution"]["timeline"]["span_hours"], 9)

    def test_offline_report_draws_the_schedule_timeline(self):
        project = Project()
        approve_hybrid(project)
        report = send_http(project, "/report.html")[2].decode("utf-8")
        self.assertIn("排程时间线", report)
        self.assertIn('<span class="tl-bar critical"', report)
        self.assertIn("完成直播联调", report)
        self.assertIn("距准备截止 48 小时，当前排程富余 39 小时", report)
        self.assertIn("需立即启动：</b>完成直播联调", report)
        self.assertIn("</p>\n<ol>", report)

    def test_task_updates_are_logged_with_completion_time(self):
        project = Project(clock=lambda: datetime(2026, 11, 28, 14, 30))
        view = approve_hybrid(project)
        view = project.update_task("venue", True, view["revision"])
        self.assertEqual(view["active_plan"]["tasks"][0]["completed_at"], "2026-11-28 14:30")
        self.assertEqual(view["task_log"], [{
            "task": "venue", "title": "确认场地和场次", "owner": "场务组",
            "done": True, "at": "2026-11-28 14:30", "revision": 3}])
        view = project.update_task("venue", False, view["revision"])
        self.assertNotIn("completed_at", view["active_plan"]["tasks"][0])
        self.assertEqual([entry["done"] for entry in view["task_log"]], [True, False])
        report = send_http(project, "/report.html")[2].decode("utf-8")
        self.assertIn("执行记录", report)
        self.assertIn("2026-11-28 14:30 · 场务组 · 确认场地和场次 · 撤销完成", report)
