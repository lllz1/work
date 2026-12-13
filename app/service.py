import json
import os
import tempfile
from copy import deepcopy
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from secrets import token_urlsafe
from threading import Lock

from . import __version__
from .case import DESCRIPTION, FACTS, SAMPLES, TITLE, plan_options
from .changes import ChangeError, ChangeProposal, read_local, validate_updates
from .digest import progress_digest
from .imports import read_facts_csv
from .notices import owner_notices
from .planner import analyze, baseline, evaluate_plan, execution_board, schedule


class ConflictError(ValueError):
    pass


class StateError(RuntimeError):
    pass


def initial_state(revision=0):
    return {"revision": revision, "facts": baseline(), "history": [], "active_plan": None,
            "previous_plans": [], "comparison": None, "task_log": []}


class Project:
    def __init__(self, path=None, extract=read_local, mode="local", clock=None):
        self.path = Path(path) if path is not None else None
        self.extract = extract
        self.mode = mode
        self.clock = clock or datetime.now
        self.lock = Lock()
        self._change_drafts = {}
        self.state = initial_state()
        if self.path is not None and self.path.exists():
            self.state = self._load(self.path)

    @staticmethod
    def _load(path):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, ValueError) as error:
            raise StateError(f"无法读取项目进度文件 {path}，请检查它是否为 UTF-8 编码的 JSON。") from error
        if not isinstance(data, dict):
            raise StateError("项目进度文件的顶层结构应为 JSON 对象。")
        revision = data.get("revision")
        if type(revision) is not int or revision < 0:
            raise StateError("项目进度文件缺少有效的修订号。")
        try:
            facts = validate_updates(data.get("facts"))
        except ChangeError as error:
            raise StateError(f"项目进度文件中的活动条件无效：{error}") from error
        if set(facts) != set(FACTS):
            raise StateError("项目进度文件缺少必要的活动条件，请从样例重新开始。")
        for key in ("history", "previous_plans", "task_log"):
            if not isinstance(data.get(key, []), list):
                raise StateError(f"项目进度文件中的 {key} 字段格式不正确。")
        active_plan = data.get("active_plan")
        if active_plan is not None and not isinstance(active_plan, dict):
            raise StateError("项目进度文件中的执行方案格式不正确。")
        if active_plan is not None:
            tasks = active_plan.get("tasks")
            if not isinstance(tasks, list):
                raise StateError("项目进度文件中的执行任务格式不正确。")
            for task in tasks:
                if not isinstance(task, dict):
                    raise StateError("项目进度文件中的执行任务格式不正确。")
                if "blocker" in task:
                    blocker = task["blocker"]
                    note = blocker.get("note") if isinstance(blocker, dict) else None
                    if not isinstance(note, str) or not 1 <= len(note.strip()) <= 200:
                        raise StateError("项目进度文件中的任务阻塞说明格式不正确。")
        state = initial_state(revision)
        state.update(data)
        state["facts"] = facts
        state.setdefault("task_log", [])
        return state

    def _stamp(self):
        return self.clock().strftime("%Y-%m-%d %H:%M")

    def _view(self, state=None):
        result = deepcopy(self.state if state is None else state)
        result.setdefault("task_log", [])
        comparison = result.pop("comparison", None)
        previous = next(reversed(result["previous_plans"]), None)
        result.update(analyze(result["facts"], result["history"], comparison, previous, result["active_plan"]))
        result["execution"] = execution_board(result["active_plan"], result["facts"]["deadline_hours"])
        result["notices"] = owner_notices(result["active_plan"], result["execution"], result["history"])
        result["digest"] = progress_digest(result["active_plan"], result["execution"], result["history"],
                                           result["task_log"])
        result.update({"title": TITLE, "description": DESCRIPTION, "samples": SAMPLES, "mode": self.mode})
        result["version"] = __version__
        result["impact_baseline"] = comparison["title"] if comparison else "原始安排"
        return result

    def view(self):
        with self.lock:
            return self._view()

    def _write(self, state):
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent,
                                             prefix=".state-", delete=False) as file:
                temporary_path = Path(file.name)
                try:
                    json.dump(state, file, ensure_ascii=False, indent=2)
                    file.close()
                    os.replace(temporary_path, self.path)
                finally:
                    file.close()
                    temporary_path.unlink(missing_ok=True)
        self.state = state
        self._change_drafts.clear()
        return self._view()

    def _check_revision(self, revision):
        if type(revision) is not int or self.state["revision"] != revision:
            raise ConflictError("项目已更新，请刷新页面后重试。")

    def _extract_change(self, message, revision):
        if not isinstance(message, str) or not (1 <= len(message.strip()) <= 1500):
            raise ChangeError("请输入 1 到 1500 个字符的变更消息。")
        message = message.strip()
        with self.lock:
            self._check_revision(revision)
            facts = self.state["facts"].copy()
        proposal = self.extract(message, facts)
        if isinstance(proposal, ChangeProposal):
            proposal = replace(proposal, updates=validate_updates(proposal.updates),
                               quotes=proposal.quotes.copy(), workflow_run=proposal.workflow_run.copy())
        else:
            proposal = ChangeProposal(validate_updates(proposal))
        return message, proposal

    def add_change(self, message, revision):
        message, proposed = self._extract_change(message, revision)
        return self._apply_updates(message, proposed, revision, self.mode)

    def preview_change(self, message, revision):
        message, proposed = self._extract_change(message, revision)
        with self.lock:
            self._check_revision(revision)
            staged = self._stage_change(message, proposed, self.mode)
            change = staged["history"][-1]
            forecast = self._view(staged)
            draft_id = token_urlsafe(18)
            if len(self._change_drafts) >= 16:
                self._change_drafts.pop(next(iter(self._change_drafts)))
            self._change_drafts[draft_id] = message, proposed
            active = self.state["active_plan"]
            feasible_plans = [
                {"title": plan["title"], "hours": plan["hours"], "slack_hours": plan["slack_hours"],
                 "reusable_tasks": [task["title"] for task in plan["tasks"] if "carried_from" in task]}
                for plan in forecast["plans"] if plan["status"] == "feasible"
            ]
            review = {"draft_id": draft_id, "revision": revision, "source": self.mode,
                      "before": change["before"], "updates": change["updates"],
                      "affected_count": len(forecast["affected"]), "affected_tasks": forecast["affected"],
                      "impact_baseline": forecast["impact_baseline"], "feasible_plans": feasible_plans,
                      "archive_title": active["title"] if active else None}
            for key in ("quotes", "workflow_run"):
                if key in change:
                    review[key] = change[key]
            return review

    def confirm_change(self, draft_id, revision):
        if not isinstance(draft_id, str) or not draft_id:
            raise ChangeError("请先分析现场消息并复核变更。")
        with self.lock:
            self._check_revision(revision)
            draft = self._change_drafts.get(draft_id)
            if draft is None:
                raise ConflictError("预览已失效，请重新分析现场消息。")
            message, proposal = draft
            return self._write(self._stage_change(message, proposal, self.mode))

    def import_csv(self, filename, content, revision, *, preview):
        evidence = read_facts_csv(filename, content)
        proposed = {key: row["value"] for key, row in evidence.items()}
        if preview:
            with self.lock:
                self._check_revision(revision)
                current = self.state["facts"]
                return {"revision": revision, "rows": [
                    dict(row, key=key, before=current[key]) for key, row in evidence.items()
                ]}
        return self._apply_updates(filename.strip(), ChangeProposal(proposed), revision, "csv", evidence)

    def _apply_updates(self, message, proposed, revision, source, evidence=None):
        with self.lock:
            self._check_revision(revision)
            state = self._stage_change(message, proposed, source, evidence)
            return self._write(state)

    def _stage_change(self, message, proposal, source, evidence=None):
        state = deepcopy(self.state)
        facts = state["facts"].copy()
        updates = {key: value for key, value in proposal.updates.items() if value != facts[key]}
        if not updates:
            raise ChangeError("输入与当前条件相同，项目没有新变化。")
        state["revision"] += 1
        change = {"id": f"change-{state['revision']}", "message": message,
                  "before": {key: facts[key] for key in updates}, "updates": updates, "source": source}
        if evidence:
            change["evidence"] = {key: evidence[key] for key in updates}
        quotes = {key: proposal.quotes[key] for key in updates if key in proposal.quotes}
        if quotes:
            change["quotes"] = quotes
        if proposal.workflow_run:
            change["workflow_run"] = proposal.workflow_run.copy()
        state["history"].append(change)
        state["facts"].update(updates)
        if state["active_plan"] is not None:
            plan = state["active_plan"]
            state["comparison"] = {"title": plan["title"], "facts": facts,
                                   "tasks": [task["id"] for task in plan["tasks"]],
                                   "history_start": len(state["history"]) - 1}
            state["previous_plans"].append(plan)
            state["active_plan"] = None
        return state

    def scenario(self, updates, revision, *, preview, note=None):
        proposal = ChangeProposal(validate_updates(updates))
        if not preview:
            if not isinstance(note, str) or not 1 <= len(note.strip()) <= 400:
                raise ChangeError("请填写 1 到 400 字的确认依据。")
            return self._apply_updates(note.strip(), proposal, revision, "scenario")
        with self.lock:
            self._check_revision(revision)
            staged = self._stage_change("", proposal, "scenario")
            forecast = self._view(staged)
            return {"revision": revision, "updates": staged["history"][-1]["updates"],
                    "plans": forecast["plans"], "affected": forecast["affected"],
                    "impact_baseline": forecast["impact_baseline"]}

    def approve(self, plan_id, revision):
        with self.lock:
            self._check_revision(revision)
            state = deepcopy(self.state)
            if not isinstance(plan_id, str) or plan_id not in plan_options(state["facts"]):
                raise ChangeError("找不到适用于当前条件的方案。")
            if state["active_plan"] is not None:
                raise ConflictError("当前条件已有执行中的方案。请在条件发生变更后重新定案。")
            comparison = state.get("comparison") or {}
            previous = next(reversed(state["previous_plans"]), None)
            plan = evaluate_plan(plan_id, state["facts"], previous, comparison.get("facts"))
            if plan["status"] != "feasible":
                raise ConflictError("只有通过约束检查的方案才能确认执行。")
            state["active_plan"] = {"id": plan_id, "title": plan["title"], "approved_at": revision + 1,
                                    "hours": plan["hours"], "tasks": plan["tasks"]}
            state["revision"] += 1
            return self._write(state)

    def update_task(self, task_id, done, revision):
        if not isinstance(task_id, str) or type(done) is not bool:
            raise ChangeError("请指定任务和完成状态。")
        with self.lock:
            self._check_revision(revision)
            state = deepcopy(self.state)
            plan = state["active_plan"]
            if plan is None:
                raise ConflictError("请先确认一个方案。")
            tasks = {task["id"]: task for task in plan["tasks"]}
            if task_id not in tasks:
                raise ChangeError("这项任务不在当前方案里。")
            task = tasks[task_id]
            if task["done"] == done:
                return self._view()
            if done and task.get("blocker"):
                raise ConflictError("任务仍处于阻塞状态，请先解除阻塞。")
            if done and any(not tasks[key]["done"] for key in task["dependencies"]):
                raise ConflictError("请先完成它依赖的任务。")
            if not done and any(other["done"] and task_id in other["dependencies"] for other in tasks.values()):
                raise ConflictError("请先取消已完成的后续依赖任务。")
            task["done"] = done
            stamp = self._stamp()
            if done:
                task["completed_at"] = stamp
            else:
                task.pop("completed_at", None)
            if not done and task.pop("carried_from", None) is not None:
                retained = {key for key, item in tasks.items() if "carried_from" in item}
                for timing in schedule(tuple(tasks), retained):
                    tasks[timing["id"]].update(timing)
                plan["hours"] = max(item["finish"] for item in tasks.values())
            state["revision"] += 1
            state.setdefault("task_log", []).append({
                "task": task_id, "title": task["title"], "owner": task["owner"],
                "done": done, "at": stamp, "revision": state["revision"]})
            return self._write(state)

    def update_blocker(self, task_id, blocked, note, revision):
        if not isinstance(task_id, str) or type(blocked) is not bool:
            raise ChangeError("请指定任务和阻塞状态。")
        if blocked and (not isinstance(note, str) or not 1 <= len(note.strip()) <= 200):
            raise ChangeError("请填写 1 到 200 个字符的阻塞原因。")
        note = note.strip() if blocked else ""
        with self.lock:
            self._check_revision(revision)
            state = deepcopy(self.state)
            plan = state["active_plan"]
            if plan is None:
                raise ConflictError("请先确认一个方案。")
            tasks = {task["id"]: task for task in plan["tasks"]}
            if task_id not in tasks:
                raise ChangeError("这项任务不在当前方案里。")
            task = tasks[task_id]
            current = task.get("blocker")
            if blocked:
                if task["done"]:
                    raise ConflictError("已完成的任务不能登记阻塞。")
                if current and current.get("note") == note:
                    return self._view()
                stamp = self._stamp()
                task["blocker"] = {"note": note, "at": stamp, "revision": state["revision"] + 1}
                action = "block"
            else:
                if not current:
                    return self._view()
                task.pop("blocker", None)
                stamp = self._stamp()
                action = "unblock"
            state["revision"] += 1
            entry = {"task": task_id, "title": task["title"], "owner": task["owner"],
                     "done": False, "at": stamp, "revision": state["revision"], "action": action}
            if blocked:
                entry["note"] = note
            state.setdefault("task_log", []).append(entry)
            return self._write(state)

    def reset(self, revision):
        with self.lock:
            self._check_revision(revision)
            return self._write(initial_state(revision + 1))
