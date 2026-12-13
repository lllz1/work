import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app import agentarts_demo
from app.agentarts import AgentArts, AgentArtsError
from app.agentarts_node import main as validate_node
from app.evaluate import CASES
from test_project import workflow_stream


class AgentArtsDemoTests(unittest.TestCase):
    def test_evidence_records_workflow_results_and_reused_work(self):
        provider = AgentArts("https://agent.example/runtimes/agentarts-demo-fixture/invocations", "fixture-key")
        quotes = {"capacity": {"room_capacity": "最多容纳80人"},
                  "combined": {"room_capacity": "最多容纳80人", "host_slots": "原主讲人退出",
                               "backup_host_ready": "替补主讲已确认"},
                  "deadline": {"deadline_hours": "只剩8小时"},
                  "replan": {"deadline_hours": "只剩7小时"}}
        cases = {case.message: case for case in (*CASES, agentarts_demo.DEADLINE_AFTER_STREAM)}
        calls = []

        def open_fixture(request, timeout):
            inputs = json.loads(request.data)["inputs"]
            case = cases[inputs["query"]]
            calls.append((case.key, json.loads(inputs["context"])["room_capacity"]["value"]))
            model = {"updates": case.updates or {}, "evidence": quotes.get(case.key, {}),
                     "question": "请确认主场地最终限额。" if case.updates is None else None}
            output = validate_node(dict(inputs, model_result=json.dumps(model, ensure_ascii=False)))
            return workflow_stream(json.loads(output["change_json"]), execution_id=f"exec_{case.key}")

        provider.opener = SimpleNamespace(open=open_fixture)
        with tempfile.TemporaryDirectory() as folder:
            with (patch.object(agentarts_demo, "ROOT", Path(folder)),
                  patch.object(agentarts_demo, "read_provider", return_value=provider),
                  patch.object(agentarts_demo, "make_server") as make_server,
                  patch("sys.argv", ["agentarts_demo", "--check-only"]),
                  redirect_stdout(io.StringIO())):
                self.assertEqual(agentarts_demo.main(), 0)
                make_server.assert_not_called()
            target, = (Path(folder) / "data" / "agentarts-evidence").iterdir()
            details = (target / "evaluation.json").read_text(encoding="utf-8")
            evidence = json.loads(details)
            self.assertTrue(evidence["passed"])
            self.assertEqual(evidence["expected_cases"], 5)
            self.assertTrue(all(item["passed"] and item["workflow_run"]["execution_id"] for item in evidence["cases"]))
            continued = evidence["replanning"]
            self.assertEqual(continued["workflow_run"]["execution_id"], "exec_replan")
            self.assertEqual(continued["reviewed_plan"]["reusable_tasks"], ["完成直播联调"])
            self.assertEqual(continued["deadline_margin_hours"], 0)
            self.assertNotIn("fixture-key", details)
            self.assertNotIn("agent.example", details)
            report = (target / "demo-report.html").read_text(encoding="utf-8")
            self.assertIn("沿用完成", report)
            self.assertIn("运行编号 exec_capacity", report)
            self.assertIn("运行编号 exec_replan", report)
        self.assertEqual(calls, [("capacity", 200), ("combined", 200), ("deadline", 200), ("question", 200),
                                 ("conflict", 200), ("replan", 80)])

    def test_unavailable_workflow_stops_before_spending_more_calls(self):
        calls = []

        def fail(query, facts):
            calls.append(query)
            raise AgentArtsError("AgentArts 调用失败（HTTP 401）。")

        result, final_state = agentarts_demo.verify_workflow(SimpleNamespace(propose=fail))
        self.assertEqual(calls, [CASES[0].message])
        self.assertFalse(result["passed"])
        self.assertIn("HTTP 401", result["cases"][0]["detail"])
        self.assertIsNone(final_state)
