import unittest

from app.notices import display_value
from app.service import Project
from test_project import send_http


def approved():
    project = Project()
    view = project.add_change("场地通知：主场地最多容纳80人。", 0)
    return project, project.approve("hybrid", view["revision"])


class NoticeTests(unittest.TestCase):
    def test_notices_are_grouped_by_owner_with_schedule_and_evidence(self):
        _, view = approved()
        notices = view["notices"]
        self.assertEqual([notice["owner"] for notice in notices],
                         ["场务组", "活动组", "技术组", "报名组", "宣传组"])
        venue = notices[0]
        self.assertEqual(venue["title"], "场务组 · 现场加线上直播")
        self.assertIn("1. 确认场地和场次（第 0–2 小时）", venue["text"])
        self.assertIn("截止：距准备截止 48 小时，整体排程还需 9 小时，富余 39 小时。", venue["text"])
        self.assertIn("变更 1「场地通知：主场地最多容纳80人。」", venue["text"])
        self.assertIn("主场地观众限额：200 人 → 80 人", venue["text"])
        self.assertIn("请立即启动：完成直播联调。", notices[2]["text"])
        registration = notices[3]["text"]
        self.assertIn("等待「确认场地和场次、确认主讲与主持流程、完成直播联调」", registration)
        self.assertIn("2. 核对签到名单（第 6–8 小时，等待「更新报名分配表」）", registration)
        digital = notices[4]["text"]
        self.assertIn("2. 更新电子物料（第 8–9 小时，等待「更新报名分配表」，同组先做「重发活动通知」）", digital)

    def test_completed_tasks_leave_the_notice_and_report_keeps_the_text(self):
        project, view = approved()
        view = project.update_task("venue", True, view["revision"])
        venue = view["notices"][0]
        self.assertTrue(venue["done"])
        self.assertIn("本组任务已全部完成。", venue["text"])
        self.assertIn("已完成：确认场地和场次", venue["text"])
        report = send_http(project, "/report.html")[2].decode("utf-8")
        self.assertIn("分组通知", report)
        self.assertIn("场务组 · 现场加线上直播", report)
        self.assertIn("本组任务已全部完成。", report)

    def test_no_notices_without_an_approved_plan(self):
        self.assertEqual(Project().view()["notices"], [])

    def test_display_value(self):
        self.assertEqual(display_value(True, ""), "是")
        self.assertEqual(display_value(False, ""), "否")
        self.assertEqual(display_value(None, "人"), "待确认")
        self.assertEqual(display_value(80, "人"), "80 人")


if __name__ == "__main__":
    unittest.main()
