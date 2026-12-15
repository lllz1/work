import io
import json
import tempfile
import unittest
from http.client import HTTPResponse
from pathlib import Path
from types import SimpleNamespace

from app.agentarts import AgentArts, AgentArtsError, read_result
from app.case import SAMPLES
from app.changes import ChangeError, read_local
from app.planner import baseline
from app.server import RequestHandler
from app.service import ConflictError, Project, StateError, initial_state


def plan_status(view, plan_id):
    return next(plan["status"] for plan in view["plans"] if plan["id"] == plan_id)


class ProjectTests(unittest.TestCase):
    def test_capacity_and_speaker_reduce_viable_options(self):
        project = Project()
        view = project.add_change(SAMPLES[0]["text"], 0)
        self.assertEqual(view["facts"]["room_capacity"], 80)
        self.assertEqual(plan_status(view, "split"), "feasible")
        self.assertEqual(plan_status(view, "backup_room"), "pending")
        impact = {task["id"]: task for task in view["affected"]}
        self.assertEqual(impact["notice"]["upstream"], ["registration"])
        self.assertEqual(impact["notice"]["changes"], ["change-1"])
        view = project.add_change(SAMPLES[1]["text"], view["revision"])
        self.assertEqual(plan_status(view, "split"), "blocked")
        self.assertEqual(plan_status(view, "hybrid"), "feasible")
        with self.assertRaises(ConflictError):
            project.approve("split", view["revision"])

    def test_new_change_traces_tasks_from_the_previously_chosen_plan(self):
        project = Project()
        view = project.add_change(SAMPLES[0]["text"], 0)
        view = project.approve("hybrid", view["revision"])
        view = project.update_task("venue", True, view["revision"])
        view = project.add_change("直播设备不可用。", view["revision"])
        self.assertIsNone(view["active_plan"])
        self.assertEqual(view["impact_baseline"], "现场加线上直播")
        impacted = {task["id"]: task for task in view["affected"]}
        self.assertEqual(impacted["stream"]["fields"], ["stream_ready"])
        self.assertIn("stream", impacted["registration"]["upstream"])
        self.assertEqual(plan_status(view, "hybrid"), "blocked")
        self.assertTrue(view["previous_plans"][0]["tasks"][0]["done"])

    def test_deadline_or_speaker_change_has_a_distinct_recovery_plan(self):
        cases = [(2, "backup_host", "host_slots", 0), (3, "digital", "deadline_hours", 8)]
        for index, plan_id, fact, value in cases:
            with self.subTest(plan=plan_id):
                view = Project().add_change(SAMPLES[index]["text"], 0)
                self.assertEqual(view["facts"][fact], value)
                self.assertEqual(plan_status(view, "original"), "blocked")
                self.assertEqual(plan_status(view, plan_id), "feasible")

    def test_completed_tasks_and_revision_survive_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "data" / "state.json"
            project = Project(path)
            updated = project.add_change(SAMPLES[0]["text"], 0)
            approved = project.approve("split", updated["revision"])
            with self.assertRaises(ConflictError):
                project.update_task("notice", True, approved["revision"])
            with self.assertRaises(ConflictError):
                project.reset(updated["revision"])
            done = project.update_task("venue", True, approved["revision"])
            restored = Project(path).view()
            self.assertEqual(restored["revision"], done["revision"])
            self.assertTrue(restored["active_plan"]["tasks"][0]["done"])

    def test_uncertain_inputs_and_duplicate_updates_do_not_create_revisions(self):
        project = Project()
        with self.assertRaises(ChangeError):
            project.add_change("要不把主场地限额改为80人？", 0)
        with self.assertRaises(ChangeError):
            project.add_change("主场地限额80人。主场地限额120人。", 0)
        self.assertEqual(project.view()["revision"], 0)
        self.assertEqual(read_local("备用场地最多容纳180人。", baseline()), {"backup_room_capacity": 180})
        view = project.add_change(SAMPLES[0]["text"], 0)
        with self.assertRaises(ChangeError):
            project.add_change(SAMPLES[0]["text"], view["revision"])
        self.assertEqual(project.view()["revision"], view["revision"])


def workflow_stream(output, *, status="succeeded", code=1, **run):
    events = [{"event": "workflow_started"}, {"event": "workflow_finished", "data": {
        "status": {"desc": status, "code": code}, "outputs": {"user_fields": {"change_json": json.dumps(output)}},
        **run,
    }}]
    return io.BytesIO(b"\n\n".join(b"data: " + json.dumps(event).encode() for event in events))


class AgentArtsTests(unittest.TestCase):
    def test_mock_workflow_request_and_response(self):
        provider = AgentArts("https://agent.example/runtimes/agent-arts-fixture/invocations", "fixture-key")
        request_args = []

        def mock_open(request, timeout):
            request_args.append(request)
            return workflow_stream({"updates": {"room_capacity": 80}})

        provider.opener = SimpleNamespace(open=mock_open)
        view = Project(extract=provider.extract, mode="agentarts").add_change("主会场只收八十位。", 0)
        self.assertEqual(view["facts"]["room_capacity"], 80)
        self.assertEqual(view["history"][0]["source"], "agentarts")
        request = request_args[0]
        self.assertEqual(request.get_header("Authorization"), "Bearer fixture-key")
        self.assertEqual(request.get_header("X-invoke-mode"), "published")
        inputs = json.loads(request.data)["inputs"]
        self.assertEqual(inputs["query"], "主会场只收八十位。")
        self.assertEqual(json.loads(inputs["context"])["room_capacity"]["value"], 200)

    def test_failure_and_clarification_are_distinct(self):
        with self.assertRaises(AgentArtsError):
            read_result(workflow_stream({}, status="failed", code=2))
        with self.assertRaisesRegex(ChangeError, "请确认"):
            read_result(workflow_stream({"updates": {}, "question": "请确认场地最终容量。"}))
        with self.assertRaises(AgentArtsError):
            read_result(workflow_stream({"updates": {"room_capacity": True}}))

    def test_multiline_transport_and_error_before_finished_event(self):
        response = io.BytesIO(b'event: message\r\ndata: {"event":"workflow_finished",\r\n'
                              b'data: "data":{"status":{"code":1,"desc":"succeeded"},'
                              b'"outputs":{"responseContent":{"updates":{"room_capacity":80}}}}}\r\n\r\n')
        self.assertEqual(read_result(response), {"room_capacity": 80})
        failure = workflow_stream({}, status="failed", code=2, execution_id="exec_failed")
        response = io.BytesIO(b'data: {"event":"error","data":{"message":"internal detail"}}\n\n' + failure.read())
        with self.assertRaises(AgentArtsError) as raised:
            read_result(response)
        self.assertEqual(raised.exception.workflow_run, {"execution_id": "exec_failed"})
        self.assertNotIn("internal detail", str(raised.exception))

    def test_structured_error_keeps_safe_diagnostics_and_redacts_secrets(self):
        detail = ("执行报错，错误码：101563，错误信息：Get model streaming output error, msg=[100025]"
                  "Model request error: Failed to retrieve the request header. "
                  "The Authorization header is empty. api_key=super-secret-value "
                  "Authorization: Bearer top-secret-token https://private.example/account/123\n"
                  "Traceback (most recent call last):\n  File \"service.py\", line 8")
        events = [
            {"event": "error", "data": {
                "code": "101563", "error_code": "AgentArts.101563", "node_name": "代码",
                "node_type": "Code", "message": detail,
            }},
            {"event": "workflow_finished", "data": {
                "status": {"code": 2, "desc": "failed"}, "execution_id": "exec_auth",
                "start_time": 1697000000000, "end_time": 1697000000106,
            }},
        ]
        response = io.BytesIO(b"\n\n".join(b"data: " + json.dumps(event).encode() for event in events))
        with self.assertRaises(AgentArtsError) as raised:
            read_result(response)
        run = raised.exception.workflow_run
        self.assertEqual(run, {
            "execution_id": "exec_auth", "duration_ms": 106,
            "error_code": "AgentArts.101563", "node_name": "代码",
            "error_message": "模型鉴权失败，部署后的工作流未取得有效的 MaaS Authorization",
        })
        message = str(raised.exception)
        self.assertIn("AgentArts.101563", message)
        self.assertIn("节点「代码」", message)
        self.assertIn("模型鉴权失败", message)
        serialized = json.dumps(run, ensure_ascii=False) + message
        for secret in ("super-secret-value", "top-secret-token", "private.example", "Traceback"):
            self.assertNotIn(secret, serialized)

    def test_generic_structured_error_is_shortened_and_sanitized(self):
        detail = ("上游失败，token=abc123，details: " + "说明" * 120
                  + "\nFile \"worker.py\", line 9, in run\n" + "y" * 300)
        event = {"event": "exception", "data": {
            "code": 123456, "node_name": "HTTP 请求", "message": detail,
        }}
        response = io.BytesIO(b"data: " + json.dumps(event).encode())
        with self.assertRaises(AgentArtsError) as raised:
            read_result(response)
        run = raised.exception.workflow_run
        self.assertEqual(run["error_code"], "AgentArts.123456")
        self.assertEqual(run["node_name"], "HTTP 请求")
        self.assertLessEqual(len(run["error_message"]), 180)
        self.assertTrue(run["error_message"].endswith("…"))
        self.assertNotIn("abc123", run["error_message"])
        self.assertNotIn("worker.py", str(raised.exception))
        self.assertNotIn("y" * 40, str(raised.exception))

    def test_flat_error_event_is_supported(self):
        response = io.BytesIO(('data: {"event":"error","error_code":"AgentArts.200001",'
                               '"node_name":"大模型","message":"quota exceeded"}\n\n').encode())
        with self.assertRaises(AgentArtsError) as raised:
            read_result(response)
        self.assertEqual(raised.exception.workflow_run, {
            "error_code": "AgentArts.200001", "node_name": "大模型",
            "error_message": "模型调用配额已用尽或触发限流",
        })
        self.assertIn("AgentArts.200001", str(raised.exception))


class StateFileTests(unittest.TestCase):
    def test_corrupt_state_file_reports_a_clear_error(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "state.json"
            path.write_text("{not json", encoding="utf-8")
            with self.assertRaises(StateError) as raised:
                Project(path)
            self.assertIn("无法读取项目进度文件", str(raised.exception))

    def test_state_file_missing_conditions_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "state.json"
            path.write_text(json.dumps({"revision": 3, "facts": {"attendees": 160}}), encoding="utf-8")
            with self.assertRaisesRegex(StateError, "缺少必要的活动条件"):
                Project(path)

    def test_legacy_state_without_task_log_loads_with_defaults(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "state.json"
            state = initial_state()
            state.pop("task_log")
            path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
            self.assertEqual(Project(path).view()["task_log"], [])

    def test_view_reports_version(self):
        from app import __version__
        self.assertEqual(Project().view()["version"], __version__)


class MemorySocket:
    def __init__(self, data):
        self.incoming = io.BytesIO(data)
        self.outgoing = bytearray()

    def makefile(self, *_args):
        return self.incoming

    def sendall(self, data):
        self.outgoing.extend(data)


class QuietHandler(RequestHandler):
    def log_message(self, *_args):
        pass


def send_http(project, path, data=None, *, host="127.0.0.1"):
    body = b"" if data is None else json.dumps(data, ensure_ascii=False).encode("utf-8")
    method = "GET" if data is None else "POST"
    headers = f"{method} {path} HTTP/1.1\r\nHost: {host}\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n"
    socket = MemorySocket(headers.encode("ascii") + body)
    QuietHandler(socket, ("127.0.0.1", 8765), SimpleNamespace(project=project))
    response = HTTPResponse(MemorySocket(socket.outgoing))
    response.begin()
    return response.status, response.headers.get_content_type(), response.read()


class HttpTests(unittest.TestCase):
    def test_assets_and_project_flow(self):
        project = Project()
        for path, media in [("/", "text/html"), ("/app.js", "text/javascript"), ("/styles.css", "text/css")]:
            status, content_type, body = send_http(project, path)
            self.assertEqual((status, content_type), (200, media))
            self.assertTrue(body)
        status, _, body = send_http(project, "/")
        self.assertIn(b'id="execution-risk"', body)
        self.assertIn(b'id="digest"', body)
        self.assertIn(b'id="export-execution"', body)
        self.assertIn(b'id="team-board"', body)
        self.assertIn(b'id="blocker-dialog"', body)
        self.assertIn(b'value="blocked"', body)
        self.assertIn("需立即开始".encode("utf-8"), body)

        status, _, body = send_http(project, "/api/state")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["revision"], 0)
        status, _, body = send_http(project, "/api/changes", {"message": SAMPLES[0]["text"], "revision": 0})
        self.assertEqual(status, 200)
        state = json.loads(body)
        self.assertEqual(plan_status(state, "hybrid"), "feasible")
        status, _, body = send_http(project, "/api/approval", {"plan_id": "hybrid", "revision": state["revision"]})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["active_plan"]["id"], "hybrid")
        status, _, _ = send_http(project, "/api/reset", {"revision": 0})
        self.assertEqual(status, 409)
        status, _, _ = send_http(project, "/api/state", host="example.invalid")
        self.assertEqual(status, 400)
