import json
import os
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import uuid4

from .case import FACTS
from .changes import ClarificationNeeded, validate_updates


class AgentArtsError(RuntimeError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def read_result(response):
    size = 0
    while line := response.readline(131073):
        size += len(line)
        if len(line) > 131072 or size > 1048576:
            raise AgentArtsError("AgentArts 响应超过读取限制。")
        if not line.startswith(b"data:"):
            continue
        try:
            event = json.loads(line[5:])
        except (ValueError, UnicodeError) as error:
            raise AgentArtsError("AgentArts 事件格式无效。") from error
        if not isinstance(event, dict):
            raise AgentArtsError("AgentArts 事件格式无效。")
        if event.get("event") in {"exception", "error"}:
            raise AgentArtsError("AgentArts 工作流运行失败，请查看运行时日志。")
        if event.get("event") == "workflow_finished":
            return read_finished_event(event)
    raise AgentArtsError("AgentArts 未返回工作流完成事件。")


def read_finished_event(event):
    data = event.get("data")
    status = data.get("status") if isinstance(data, dict) else None
    if not isinstance(status, dict) or status.get("code") != 1 or status.get("desc") != "succeeded":
        raise AgentArtsError("AgentArts 工作流未成功完成。")
    outputs = data.get("outputs")
    fields = outputs.get("user_fields") if isinstance(outputs, dict) else None
    raw = fields.get("change_json") if isinstance(fields, dict) else None
    if raw is None and isinstance(outputs, dict):
        raw = outputs.get("responseContent")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError as error:
            raise AgentArtsError("AgentArts 输出不是有效的 JSON，请检查结束节点配置。") from error
    if not isinstance(raw, dict) or "updates" not in raw:
        raise AgentArtsError("AgentArts 缺少约定的变更输出字段。")
    question = raw.get("question")
    if raw["updates"] == {} and isinstance(question, str) and question.strip():
        raise ClarificationNeeded(question.strip()[:240])
    return validate_updates(raw["updates"])


def workflow_inputs(query, facts):
    context = {key: {"label": spec.label, "unit": spec.unit, "value": facts[key],
                     "type": "integer" if spec.unit else "boolean|null"} for key, spec in FACTS.items()}
    return {"query": query, "context": json.dumps(context, ensure_ascii=False)}


class AgentArts:
    def __init__(self, endpoint, key):
        address = urlsplit(endpoint)
        if (address.scheme != "https" or not address.hostname or address.username or address.password
                or address.query or address.fragment
                or not re.fullmatch(r"/runtimes/[A-Za-z0-9_-]{1,64}/invocations", address.path)):
            raise ValueError("请填写 AgentArts 控制台提供的 HTTPS 工作流调用路径。")
        if any(character in key for character in "\r\n"):
            raise ValueError("AgentArts API Key 格式无效。")
        self.endpoint = endpoint
        self.key = key
        self.opener = build_opener(NoRedirect())

    @classmethod
    def from_environment(cls):
        endpoint = os.environ.get("AGENTARTS_INVOCATION_URL", "").strip()
        key = os.environ.get("AGENTARTS_API_KEY", "").strip()
        if not endpoint and not key:
            return None
        if not endpoint or not key:
            raise ValueError("请同时设置 AGENTARTS_INVOCATION_URL 与 AGENTARTS_API_KEY。")
        return cls(endpoint, key)

    def extract(self, query, facts):
        payload = {"inputs": workflow_inputs(query, facts)}
        request = Request(self.endpoint, method="POST", data=json.dumps(payload, ensure_ascii=False).encode("utf-8"), headers={
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
            "Authorization": f"Bearer {self.key}",
            "x-hw-agentarts-session-id": uuid4().hex,
        })
        try:
            with self.opener.open(request, timeout=15) as response:
                return read_result(response)
        except HTTPError as error:
            raise AgentArtsError(f"AgentArts 调用失败（HTTP {error.code}）。请核对部署状态和 API Key。") from error
        except (URLError, TimeoutError, OSError) as error:
            raise AgentArtsError("暂时无法连接 AgentArts，请检查调用地址和网络。") from error
