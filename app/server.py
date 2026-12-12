import argparse
import json
import logging
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from .agentarts import AgentArts, AgentArtsError
from .changes import ChangeError, ClarificationNeeded
from .export import execution_csv
from .report import report_html
from .service import ConflictError, Project, StateError


ROOT = Path(__file__).resolve().parent.parent
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/facts-template.csv": ("facts-template.csv", "text/csv; charset=utf-8"),
}


class BadRequest(ValueError):
    pass


class RequestHandler(BaseHTTPRequestHandler):
    def _send(self, status, content, media_type, filename=None):
        self.send_response(status)
        self.send_header("Content-Type", media_type)
        self.send_header("Content-Length", str(len(content)))
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(content)

    def _json(self, status, payload):
        self._send(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _local_host(self):
        hostname = self.headers.get("Host", "").partition(":")[0].lower()
        if hostname in {"127.0.0.1", "localhost"}:
            return True
        self._json(400, {"error": "请从本机地址打开演示页面。"})
        return False

    def _body(self):
        if self.headers.get_content_type() != "application/json":
            raise BadRequest("请求应使用 JSON 格式。")
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 65536:
                raise BadRequest("请求大小无效。")
            body = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeError, ValueError) as error:
            raise BadRequest("请求不是有效的 JSON。") from error
        if not isinstance(body, dict):
            raise BadRequest("请求必须是 JSON 对象。")
        return body

    def do_GET(self):
        if not self._local_host():
            return
        path = urlsplit(self.path).path
        if path == "/api/state":
            self._json(200, self.server.project.view())
        elif path == "/execution.csv":
            content = execution_csv(self.server.project.view())
            if content is None:
                self._json(404, {"error": "请先确认一个方案，再导出执行清单。"})
            else:
                self._send(200, content.encode("utf-8"), "text/csv; charset=utf-8", "execution-plan.csv")
        elif path == "/report.html":
            content = report_html(self.server.project.view()).encode("utf-8")
            self._send(200, content, "text/html; charset=utf-8", "project-report.html")
        elif path in STATIC:
            filename, media_type = STATIC[path]
            self._send(200, (ROOT / "web" / filename).read_bytes(), media_type)
        else:
            self._json(404, {"error": "找不到该页面。"})

    def do_POST(self):
        if not self._local_host():
            return
        path = urlsplit(self.path).path
        project = self.server.project
        actions = {
            "/api/changes": lambda body: project.add_change(body.get("message"), body.get("revision")),
            "/api/changes/preview": lambda body: project.preview_change(body.get("message"), body.get("revision")),
            "/api/changes/apply": lambda body: project.confirm_change(body.get("draft_id"), body.get("revision")),
            "/api/scenario/preview": lambda body: project.scenario(body.get("updates"), body.get("revision"), preview=True),
            "/api/scenario/apply": lambda body: project.scenario(body.get("updates"), body.get("revision"), preview=False,
                                                                  note=body.get("note")),
            "/api/import/preview": lambda body: project.import_csv(body.get("filename"), body.get("content"), body.get("revision"), preview=True),
            "/api/import": lambda body: project.import_csv(body.get("filename"), body.get("content"), body.get("revision"), preview=False),
            "/api/approval": lambda body: project.approve(body.get("plan_id"), body.get("revision")),
            "/api/tasks": lambda body: project.update_task(body.get("task_id"), body.get("done"), body.get("revision")),
            "/api/tasks/blocker": lambda body: project.update_blocker(
                body.get("task_id"), body.get("blocked"), body.get("note"), body.get("revision")),
            "/api/reset": lambda body: project.reset(body.get("revision")),
        }
        if path not in actions:
            self._json(404, {"error": "找不到该操作。"})
            return
        try:
            result = actions[path](self._body())
        except BadRequest as error:
            self._json(400, {"error": str(error)})
        except (AgentArtsError, ClarificationNeeded) as error:
            payload = {"error": str(error)}
            if error.workflow_run:
                payload["workflow_run"] = error.workflow_run
            self._json(502 if isinstance(error, AgentArtsError) else 422, payload)
        except ChangeError as error:
            self._json(422, {"error": str(error)})
        except ConflictError as error:
            self._json(409, {"error": str(error)})
        except OSError:
            logging.exception("Failed to process project change")
            self._json(500, {"error": "保存项目失败，请重试。"})
        else:
            self._json(200, result)


def make_server(project, port):
    server = ThreadingHTTPServer(("127.0.0.1", port), RequestHandler)
    server.project = project
    return server


def main():
    parser = argparse.ArgumentParser(description="运行校园活动应变智能体原型")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--state-file", type=Path, default=ROOT / "data" / "state.json")
    parser.add_argument("--open-browser", action="store_true", help="启动时在默认浏览器中打开演示")
    args = parser.parse_args()
    try:
        provider = AgentArts.from_environment()
    except ValueError as error:
        parser.error(str(error))
    try:
        project = (Project(args.state_file, extract=provider.propose, mode="agentarts")
                   if provider else Project(args.state_file))
    except StateError as error:
        parser.error(str(error))
    with make_server(project, args.port) as server:
        url = f"http://127.0.0.1:{server.server_port}"
        print(f"演示地址 {url}", flush=True)
        if args.open_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
