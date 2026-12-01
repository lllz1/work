import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from app.case import SAMPLES
from app.changes import ChangeError
from app.export import execution_csv
from app.service import ConflictError, Project, StateError
from test_project import send_http


def approved():
    project = Project(clock=lambda: datetime(2026, 11, 30, 10, 0))
    view = project.add_change(SAMPLES[0]["text"], 0)
    return project, project.approve("hybrid", view["revision"])


class BlockerTests(unittest.TestCase):
    def test_blocker_marks_the_task_and_prevents_completion(self):
        project, view = approved()
        self.assertEqual((view["execution"]["blocked_count"], view["execution"]["ready_count"]), (0, 3))
        view = project.update_blocker("stream", True, "直播设备尚未送达。", view["revision"])
        self.assertEqual((view["execution"]["blocked_count"], view["execution"]["ready_count"]), (1, 2))
        self.assertEqual(view["execution"]["blocked_tasks"], ["stream"])
        self.assertTrue(view["execution"]["tasks"]["stream"]["blocked"])
        self.assertFalse(view["execution"]["tasks"]["stream"]["start_now"])
        self.assertTrue(view["execution"]["timeline"]["lanes"][2]["tasks"][0]["blocked"])
        self.assertEqual(view["active_plan"]["tasks"][2]["blocker"]["note"], "直播设备尚未送达。")
        self.assertEqual(view["task_log"][-1]["action"], "block")
        self.assertEqual(view["task_log"][-1]["note"], "直播设备尚未送达。")
        with self.assertRaises(ConflictError):
            project.update_task("stream", True, view["revision"])

    def test_blocker_appears_in_digest_notices_report_and_csv(self):
        project, view = approved()
        view = project.update_blocker("stream", True, "直播设备尚未送达。", view["revision"])
        self.assertIn("当前阻塞：完成直播联调（技术组）：直播设备尚未送达。", view["digest"]["text"])
        self.assertNotIn("。。", view["digest"]["text"])
        self.assertIn("当前阻塞：完成直播联调：直播设备尚未送达。", view["notices"][2]["text"])
        self.assertNotIn("。。", view["notices"][2]["text"])
        report = send_http(project, "/report.html")[2].decode("utf-8")
        self.assertIn("<b>当前阻塞：</b>完成直播联调（技术组）：直播设备尚未送达。", report)
        self.assertNotIn("。。", report)
        self.assertIn("报告阻塞 · 直播设备尚未送达。", report)
        exported = execution_csv(view)
        self.assertIn("已阻塞", exported)
        self.assertIn("直播设备尚未送达。", exported)

    def test_blocker_can_be_updated_and_cleared(self):
        project, view = approved()
        view = project.update_blocker("stream", True, "设备未到。", view["revision"])
        view = project.update_blocker("stream", True, "设备延迟到下午。", view["revision"])
        self.assertEqual(view["active_plan"]["tasks"][2]["blocker"]["note"], "设备延迟到下午。")
        self.assertEqual(view["execution"]["blocked_count"], 1)
        view = project.update_blocker("stream", False, "", view["revision"])
        self.assertNotIn("blocker", view["active_plan"]["tasks"][2])
        self.assertEqual(view["execution"]["blocked_count"], 0)
        self.assertEqual(view["execution"]["start_now"], ["stream"])
        self.assertEqual(view["task_log"][-1]["action"], "unblock")
        view = project.update_task("stream", True, view["revision"])
        self.assertTrue(view["active_plan"]["tasks"][2]["done"])

    def test_blocker_validation_and_http_endpoint(self):
        project = Project()
        with self.assertRaises(ConflictError):
            project.update_blocker("stream", True, "设备未到。", 0)
        project, view = approved()
        with self.assertRaises(ChangeError):
            project.update_blocker("stream", True, "", view["revision"])
        with self.assertRaises(ChangeError):
            project.update_blocker("missing", True, "设备未到。", view["revision"])
        project.update_task("venue", True, view["revision"])
        with self.assertRaises(ConflictError):
            project.update_blocker("venue", True, "已经完成。", view["revision"] + 1)

        status, _, body = send_http(project, "/api/tasks/blocker", {
            "task_id": "stream", "blocked": True, "note": "设备未到。", "revision": 3})
        self.assertEqual(status, 200)
        state = json.loads(body)
        self.assertEqual(state["execution"]["blocked_tasks"], ["stream"])
        status, _, _ = send_http(project, "/api/tasks/blocker", {
            "task_id": "stream", "blocked": True, "note": "", "revision": state["revision"]})
        self.assertEqual(status, 422)

    def test_blocker_survives_reload_and_invalid_state_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "state.json"
            project = Project(path)
            view = project.add_change(SAMPLES[0]["text"], 0)
            view = project.approve("hybrid", view["revision"])
            view = project.update_blocker("stream", True, "设备未到。", view["revision"])
            restored = Project(path).view()
            self.assertEqual(restored["active_plan"]["tasks"][2]["blocker"]["note"], "设备未到。")

            data = json.loads(path.read_text(encoding="utf-8"))
            data["active_plan"]["tasks"][2]["blocker"] = {"note": ""}
            path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            with self.assertRaises(StateError):
                Project(path)


if __name__ == "__main__":
    unittest.main()
