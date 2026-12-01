import csv
import io
import unittest
from datetime import datetime

from app.case import SAMPLES
from app.export import execution_csv
from app.service import Project
from test_project import send_http


def approved():
    project = Project(clock=lambda: datetime(2026, 11, 29, 10, 15))
    view = project.add_change(SAMPLES[0]["text"], 0)
    return project, project.approve("hybrid", view["revision"])


def parse(content):
    return list(csv.reader(io.StringIO(content.lstrip("\ufeff"))))


class ExportTests(unittest.TestCase):
    def test_no_csv_without_an_approved_plan(self):
        self.assertIsNone(execution_csv(Project().view()))

    def test_csv_contains_schedule_and_execution_flags(self):
        _, view = approved()
        rows = parse(execution_csv(view))
        self.assertEqual(rows[0], [
            "方案", "修订", "任务", "负责人", "状态", "开始小时", "完成小时",
            "可延后小时", "关键任务", "立即启动", "等待事项", "完成时间", "阻塞说明",
        ])
        by_title = {row[2]: row for row in rows[1:]}
        self.assertEqual(by_title["完成直播联调"], [
            "现场加线上直播", "2", "完成直播联调", "技术组", "现在可做",
            "0", "4", "不可延后", "是", "是", "", "", "",
        ])
        self.assertEqual(by_title["确认场地和场次"][7], "2")
        self.assertEqual(by_title["更新报名分配表"][10],
                         "确认场地和场次、确认主讲与主持流程、完成直播联调")

    def test_csv_marks_completed_and_carried_work(self):
        project, view = approved()
        view = project.update_task("venue", True, view["revision"])
        rows = parse(execution_csv(view))
        venue = next(row for row in rows if row[2] == "确认场地和场次")
        self.assertEqual(venue[4:], ["已完成", "", "", "", "", "", "", "2026-11-29 10:15", ""])

        project = Project()
        view = project.add_change(SAMPLES[0]["text"], 0)
        view = project.approve("hybrid", view["revision"])
        view = project.update_task("stream", True, view["revision"])
        view = project.add_change("只剩7小时完成准备。", view["revision"])
        view = project.approve("hybrid", view["revision"])
        rows = parse(execution_csv(view))
        stream = next(row for row in rows if row[2] == "完成直播联调")
        self.assertEqual((stream[4], stream[11]), ("沿用完成", "沿用上次完成"))

    def test_http_export_uses_utf8_csv(self):
        project, _ = approved()
        status, media, body = send_http(project, "/execution.csv")
        self.assertEqual((status, media), (200, "text/csv"))
        self.assertTrue(body.startswith(b"\xef\xbb\xbf"))
        rows = parse(body.decode("utf-8"))
        self.assertIn("完成直播联调", [row[2] for row in rows])
        status, media, _ = send_http(Project(), "/execution.csv")
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()
