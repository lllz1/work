from dataclasses import asdict
from math import prod

from .case import FACTS, ORIGINAL_TASKS, PLANS, SOURCES, TASKS


def baseline():
    return {key: spec.value for key, spec in FACTS.items()}


def schedule(task_ids):
    pending = list(task_ids)
    selected = set(pending)
    result = {}
    owner_free_at = {}
    while pending:
        for task_id in pending:
            task = TASKS[task_id]
            dependencies = [key for key in task.after if key in selected]
            if any(key not in result for key in dependencies):
                continue
            start = max([owner_free_at.get(task.owner, 0)] + [result[key]["finish"] for key in dependencies])
            finish = start + task.hours
            owner_free_at[task.owner] = finish
            result[task_id] = {"id": task_id, "title": task.title, "owner": task.owner,
                               "start": start, "finish": finish, "dependencies": dependencies}
            pending.remove(task_id)
            break
        else:
            raise ValueError("任务依赖中存在循环")
    return list(result.values())


def evaluate_rule(rule, facts):
    keys = list(rule.left)
    if isinstance(rule.right, str):
        keys.append(rule.right)
    missing = [key for key in keys if facts[key] is None]
    if missing:
        return {"status": "unknown", "label": rule.label, "fields": list(dict.fromkeys(missing))}

    values = [facts[key] for key in rule.left]
    left = values[0] if len(values) == 1 else (prod(values) if rule.combine == "product" else sum(values))
    right = facts[rule.right] if isinstance(rule.right, str) else rule.right
    passed = {"gte": left >= right, "lt": left < right, "eq": left == right}[rule.operator]
    return {"status": "pass" if passed else "fail", "label": rule.label,
            "fields": list(dict.fromkeys(keys)), "left": left, "right": right, "operator": rule.operator}


def evaluate_plan(plan_id, facts):
    plan = PLANS[plan_id]
    tasks = schedule(plan.tasks)
    hours = max(task["finish"] for task in tasks)
    checks = [evaluate_rule(rule, facts) for rule in plan.rules]
    checks.append({"status": "pass" if hours <= facts["deadline_hours"] else "fail",
                   "label": "按当前排程在截止前完成", "fields": ["deadline_hours"],
                   "left": hours, "right": facts["deadline_hours"], "operator": "lte"})
    statuses = {check["status"] for check in checks}
    status = "blocked" if "fail" in statuses else "pending" if "unknown" in statuses else "feasible"
    return {"id": plan_id, "title": plan.title, "approach": plan.approach, "status": status,
            "hours": hours, "checks": checks, "tasks": tasks}


def affected_tasks(facts, history, comparison=None):
    original = comparison["facts"] if comparison else baseline()
    task_ids = comparison["tasks"] if comparison else ORIGINAL_TASKS
    start = comparison["history_start"] if comparison else 0
    changed = {key for key, value in facts.items() if value != original[key]}
    latest = {}
    for item in history[start:]:
        for key in item["updates"]:
            latest[key] = item["id"]

    affected = {}
    for task in schedule(task_ids):
        spec = TASKS[task["id"]]
        fields = [key for key in spec.watches if key in changed]
        upstream = [key for key in task["dependencies"] if key in affected]
        if fields or upstream:
            evidence = [latest[key] for key in fields if key in latest]
            for key in upstream:
                evidence.extend(affected[key]["changes"])
            affected[task["id"]] = {"id": task["id"], "title": spec.title, "owner": spec.owner,
                                    "fields": fields, "upstream": upstream, "source": spec.source,
                                    "changes": list(dict.fromkeys(evidence))}
    return list(affected.values())


def analyze(facts, history, comparison=None):
    plans = [evaluate_plan(key, facts) for key in PLANS]
    order = {"feasible": 0, "pending": 1, "blocked": 2}
    plans.sort(key=lambda plan: order[plan["status"]])
    return {"catalog": {key: asdict(spec) for key, spec in FACTS.items()}, "sources": SOURCES,
            "affected": affected_tasks(facts, history, comparison), "plans": plans}
