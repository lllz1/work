import json
import os
import re
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import uuid4

from .case import FACTS
from .changes import ChangeError, ChangeProposal, ClarificationNeeded, validate_updates


class AgentArtsError(RuntimeError):
    def __init__(self, message, *, workflow_run=None):
        super().__init__(message)
        self.workflow_run = workflow_run or {}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def event_stream(response):
    def decode(payload):
        try:
            event = json.loads(b"\n".join(payload))
        except (ValueError, RecursionError) as error:
            raise AgentArtsError("AgentArts 事件格式无效。") from error
        if not isinstance(event, dict):
            raise AgentArtsError("AgentArts 事件格式无效。")
        return event

    size = 0
    payload = []
    while line := response.readline(131073):
        size += len(line)
        if len(line) > 131072 or size > 1048576:
            raise AgentArtsError("AgentArts 响应超过读取限制。")
        if line.startswith(b"data:"):
            payload.append(line[5:].rstrip(b"\r\n"))
        elif payload and line in (b"\n", b"\r\n"):
            yield decode(payload)
            payload.clear()
    if payload:
        yield decode(payload)


def workflow_details(data):
    if not isinstance(data, dict):
        return {}
    result = {}
    execution_id = data.get("execution_id")
    if isinstance(execution_id, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", execution_id):
        result["execution_id"] = execution_id
    start, end = data.get("start_time"), data.get("end_time")
    if type(start) is int and type(end) is int and 0 <= start <= end:
        result["duration_ms"] = end - start
    return result


def error_details(data):
    if not isinstance(data, dict):
        return {}
    result = workflow_details(data)
    code = data.get("error_code") or data.get("code")
    if isinstance(code, (str, int)) and not isinstance(code, bool):
        code = str(code).strip()
        if re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,63}", code):
            result["error_code"] = code
        elif re.fullmatch(r"[0-9]{1,12}", code):
            result["error_code"] = f"AgentArts.{code}"
    node_name = data.get("node_name")
    if isinstance(node_name, str):
        node_name = re.sub(r"\s+", " ", node_name).strip()
        if re.fullmatch(r"[\w\u4e00-\u9fff ._-]{1,40}", node_name):
            result["node_name"] = node_name
    reason = safe_error_reason(data.get("message"), structured="error_code" in result)
    if reason:
        result["error_message"] = reason
    return result


def safe_error_reason(message, *, structured=False):
    if not isinstance(message, str):
        return None
    text = message.strip()
    if not text:
        return None
    lowered = text.lower()
    if ("authorization header is empty" in lowered
            or "failed to retrieve the request header" in lowered):
        return "模型鉴权失败，部署后的工作流未取得有效的 MaaS Authorization"
    if "runtime service is not activated" in lowered or "activation failed" in lowered:
        return "AgentArts 运行时服务未激活或激活失败"
    if "get model streaming output error" in lowered:
        return "模型调用失败，请检查模型鉴权、服务状态和调用配额"
    if any(marker in lowered for marker in ("quota exceeded", "rate limit", "too many requests")):
        return "模型调用配额已用尽或触发限流"
    if not structured:
        return None
    text = re.split(r"(?i)\bTraceback \(most recent call last\):|(?:\r?\n)\s*File ", text, maxsplit=1)[0]
    text = re.sub(r"https?://[^\s]+", "[链接已省略]", text)
    text = re.sub(r"(?i)\b(authorization)\b(\s*[:=：]\s*)(?:(?:bearer|basic)\s+)?[^\s,;，。]+",
                  r"\1\2[已脱敏]", text)
    text = re.sub(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{4,}", r"\1 [已脱敏]", text)
    text = re.sub(
        r"(?i)\b(api[-_ ]?key|access[-_ ]?key|secret[-_ ]?key|access[-_ ]?token|"
        r"refresh[-_ ]?token|token|secret|password|密钥)\b(\s*[:=：]\s*)[^\s,;，。]+",
        r"\1\2[已脱敏]", text)
    text = re.sub(r"\b[A-Za-z0-9_-]{32,}\b", "[已脱敏]", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > 180:
        text = text[:179].rstrip() + "…"
    return text or None


def failure_message(run):
    if not run:
        return "AgentArts 工作流运行失败，请查看运行时日志。"
    facts = []
    if run.get("error_code"):
        facts.append(run["error_code"])
    if run.get("node_name"):
        facts.append(f"节点「{run['node_name']}」")
    message = "AgentArts 工作流运行失败"
    if facts:
        message += f"（{'，'.join(facts)}）"
    if run.get("error_message"):
        return message + f"：{run['error_message'].rstrip('。.!！')}。"
    return message + "，请查看运行时日志。"


def read_proposal(response, query=None):
    failure = None
    for event in event_stream(response):
        kind, data = event.get("event"), event.get("data")
        if kind in ("exception", "error"):
            failure = error_details(event) | error_details(data)
        elif kind == "workflow_finished":
            if failure is not None:
                run = failure | workflow_details(data)
                raise AgentArtsError(failure_message(run), workflow_run=run)
            return read_finished_event(data, query)
        elif kind == "end":
            break
    if failure is not None:
        raise AgentArtsError(failure_message(failure), workflow_run=failure)
    raise AgentArtsError("AgentArts 未返回工作流完成事件。")


def read_result(response):
    return read_proposal(response).updates


def read_finished_event(data, query):
    run = workflow_details(data)
    status = data.get("status") if isinstance(data, dict) else None
    if not isinstance(status, dict) or type(status.get("code")) is not int or status["code"] != 1:
        raise AgentArtsError("AgentArts 工作流未成功完成，请查看运行时日志。", workflow_run=run)
    if status.get("desc") == "waiting":
        raise AgentArtsError("AgentArts 工作流正在等待节点输入，请检查是否按指南配置为单次执行。", workflow_run=run)
    if status.get("desc") != "succeeded":
        raise AgentArtsError("AgentArts 工作流未成功完成，请查看运行时日志。", workflow_run=run)
    outputs = data.get("outputs")
    fields = outputs.get("user_fields") if isinstance(outputs, dict) else None
    raw = fields.get("change_json") if isinstance(fields, dict) else None
    if raw is None and isinstance(outputs, dict):
        raw = outputs.get("responseContent")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, RecursionError) as error:
            raise AgentArtsError("AgentArts 输出不是有效的 JSON，请检查结束节点配置。", workflow_run=run) from error
    if not isinstance(raw, dict) or "updates" not in raw:
        raise AgentArtsError("AgentArts 缺少约定的变更输出字段。", workflow_run=run)

    outcome, question, quotes = raw.get("outcome"), raw.get("question"), raw.get("evidence")
    if outcome == "invalid":
        messages = {"input": "输入或模型输出无法解析", "contract": "模型未按约定返回变更或澄清问题",
                    "field": "模型返回了未定义的字段或无效的值", "evidence": "模型引文与原消息不符或缺失"}
        issue = raw.get("issue")
        detail = messages.get(issue) if isinstance(issue, str) else None
        detail = detail or "变更提取未通过代码节点校验"
        raise AgentArtsError(f"AgentArts 校验失败。{detail}，请查看代码节点的输入输出。", workflow_run=run)
    if (outcome in (None, "clarify") and raw["updates"] == {} and quotes in (None, {})
            and isinstance(question, str) and question.strip()):
        raise ClarificationNeeded(question.strip()[:240], workflow_run=run, outcome=outcome)
    if outcome not in (None, "ok") or question is not None:
        raise AgentArtsError("AgentArts 变更与澄清字段不符合约定，请检查代码节点。", workflow_run=run)
    try:
        updates = validate_updates(raw["updates"])
    except ChangeError as error:
        raise AgentArtsError("AgentArts 返回了无效的变更字段或值，请检查代码节点。", workflow_run=run) from error
    if outcome is None and quotes is None:
        return ChangeProposal(updates, workflow_run=run)
    if (not isinstance(quotes, dict) or quotes.keys() != updates.keys()
            or any(not isinstance(quote, str) or not quote.strip() or len(quote) > 240
                   or (query is not None and quote not in query) for quote in quotes.values())):
        raise AgentArtsError("AgentArts 返回的引文无法在原消息中逐项核对，请检查代码节点。", workflow_run=run)
    return ChangeProposal(updates, quotes, run)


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
        return self.propose(query, facts).updates

    def propose(self, query, facts):
        payload = {"inputs": workflow_inputs(query, facts)}
        request = Request(self.endpoint, method="POST", data=json.dumps(payload, ensure_ascii=False).encode("utf-8"), headers={
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
            "Authorization": f"Bearer {self.key}",
            "x-hw-agentarts-session-id": uuid4().hex,
            "X-Invoke-Mode": "published",
        })
        try:
            with self.opener.open(request, timeout=30) as response:
                return read_proposal(response, query)
        except HTTPError as error:
            error.close()
            hints = {401: "请核对该运行时的 API Key。", 403: "请核对运行时访问权限和模型授权。",
                     404: "请核对调用路径和实例的部署版本。", 429: "请核对模型或运行时的调用配额。"}
            hint = hints.get(error.code, "请查看运行时日志及部署状态。")
            raise AgentArtsError(f"AgentArts 调用失败（HTTP {error.code}）。{hint}") from error
        except TimeoutError as error:
            raise AgentArtsError("AgentArts 响应超时，请查看云端运行日志后重试。") from error
        except (OSError, HTTPException) as error:
            if isinstance(error, URLError) and isinstance(error.reason, TimeoutError):
                raise AgentArtsError("AgentArts 连接超时，请检查网络后重试。") from error
            raise AgentArtsError("暂时无法连接 AgentArts，请检查调用地址和网络。") from error
