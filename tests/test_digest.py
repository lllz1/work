import unittest
from datetime import datetime

from app.case import SAMPLES
from app.service import Project
from test_project import send_http


def approved():
    project = Project(clock=lambda: datetime(2026, 11, 29, 9, 5))
    view = project.add_change(SAMPLES[0]["text"], 0)
    return project, project.approve("hybrid", view["revision"])


class DigestTests(unittest.TestCase):
    def test_no_digest_without_an_approved_plan(self):
        self.assertIsNone(Project().view()["digest"])

    def test_digest_summarizes_status_workload_and_next_steps(self):
        _, view = approved()
        digest = view["digest"]
        self.assertEqual(digest["title"], "现场加线上直播 · 执行进展")
        self.assertIsNone(digest["updated_at"])
        text = digest["text"]
        self.assertIn("【校园创客开放日 · 现场加线上直播】执行进展", text)
        self.assertIn("尚未开始；现在可做 3 项，预计还需 9 小时。", text)
        self.assertIn("截止：距准备截止 48 小时，当前排程富余 39 小时。", text)
        self.assertIn("需立即启动：完成直播联调（技术组）。", text)
        self.assertIn("1. 场务组：确认场地和场次（第 0–2 小时）", text)
        self.assertIn("2. 活动组：确认主讲与主持流程（第 0–2 小时）", text)
        self.assertIn("3. 技术组：完成直播联调（第 0–4 小时）", text)
        self.assertIn("等待前置 4 项。", text)
        self.assertIn("负责人剩余：场务组 2 小时（1 项）；活动组 2 小时（1 项）；技术组 4 小时（1 项）；"
                      "报名组 4 小时（2 项）；宣传组 3 小时（2 项）。", text)
        self.assertIn("最近变更：场地通知：主场地最多容纳80人。", text)
        self.assertIn("请各负责人完成后回执行清单勾选，进度会自动汇总。", text)

    def test_digest_updates_after_completion_with_time(self):
        project, view = approved()
        view = project.update_task("venue", True, view["revision"])
        digest = view["digest"]
        self.assertEqual(digest["updated_at"], "2026-11-29 09:05")
        text = digest["text"]
        self.assertIn("截至 2026-11-29 09:05", text)
        self.assertIn("已完成 1 / 7 项；现在可做 2 项，预计还需 9 小时。", text)
        self.assertIn("已完成：确认场地和场次（2026-11-29 09:05）。", text)
        self.assertNotIn("1. 场务组：确认场地和场次", text)
        self.assertNotIn("场务组 2 小时", text)

    def test_digest_marks_all_tasks_complete(self):
        project, view = approved()
        for task in view["active_plan"]["tasks"]:
            view = project.update_task(task["id"], True, view["revision"])
        text = view["digest"]["text"]
        self.assertIn("已完成 7 / 7 项；现在可做 0 项，预计还需 0 小时。", text)
        self.assertIn("本方案任务已全部完成。", text)
        self.assertNotIn("接下来：", text)
        self.assertNotIn("负责人剩余：", text)

    def test_digest_marks_carried_work(self):
        project = Project()
        view = project.add_change(SAMPLES[0]["text"], 0)
        view = project.approve("hybrid", view["revision"])
        view = project.update_task("stream", True, view["revision"])
        view = project.add_change("只剩7小时完成准备。", view["revision"])
        view = project.approve("hybrid", view["revision"])
        self.assertIn("完成直播联调（沿用上次完成）", view["digest"]["text"])

    def test_offline_report_contains_the_digest(self):
        project, view = approved()
        report = send_http(project, "/report.html")[2].decode("utf-8")
        self.assertIn("执行进展摘要", report)
        self.assertIn("需立即启动：完成直播联调（技术组）", report)
        self.assertIn("负责人剩余：场务组 2 小时（1 项）", report)


if __name__ == "__main__":
    unittest.main()
