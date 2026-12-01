from dataclasses import asdict
from math import prod

from .case import FACTS, ORIGINAL_TASKS, SOURCES, TASKS, plan_options


def baseline():
    return {key: spec.value for key, spec in FACTS.items()}


def schedule(task_ids, retained=()):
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
            if task_id in retained:
                start = finish = 0
            else:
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


def execution_board(plan, deadline_hours=None):
    if plan is None:
        return None
    # Approval stores tasks in dependency and assignee order. Keep the approved
    # durations and order even when a saved project predates the current catalog.
    done = {task["id"] for task in plan["tasks"] if task["done"]}
    rows = {}
    last_for_owner = {}
    predecessors = {}
    for task in plan["tasks"]:
        key = task["id"]
        blocked = bool(task.get("blocker")) and not task["done"]
        if key in done:
            rows[key] = {"status": "done", "start": 0, "finish": 0, "waiting_for": [],
                         "owner_after": None, "float_hours": None, "start_now": False,
                         "blocked": False, "blocker": None}
            continue
        waiting = [dep for dep in task["dependencies"] if dep not in done]
        earlier = last_for_owner.get(task["owner"])
        predecessors[key] = set(waiting)
        if earlier:
            predecessors[key].add(earlier)
        start = max((rows[dep]["finish"] for dep in predecessors[key]), default=0)
        duration = task["finish"] - task["start"]
        status = "waiting" if waiting else "queued" if earlier else "ready"
        rows[key] = {"status": status, "start": start, "finish": start + duration,
                     "waiting_for": waiting, "owner_after": earlier,
                     "blocked": blocked, "blocker": task.get("blocker") if blocked else None}
        last_for_owner[task["owner"]] = key

    remaining = max((row["finish"] for row in rows.values()), default=0)
    # A successor can depend on a deliverable or on the same team's availability.
    latest_finish = dict.fromkeys(predecessors, remaining)
    for key in reversed(predecessors):
        row = rows[key]
        row["float_hours"] = latest_finish[key] - row["finish"]
        latest_start = row["start"] + row["float_hours"]
        for dep in predecessors[key]:
            latest_finish[dep] = min(latest_finish[dep], latest_start)
    for key, row in rows.items():
        if row["float_hours"] is not None:
            row["start_now"] = (row["status"] == "ready" and row["float_hours"] == 0
                                and not row["blocked"])
    lanes = []
    for task in plan["tasks"]:
        lane = next((item for item in lanes if item["owner"] == task["owner"]), None)
        if lane is None:
            lane = {"owner": task["owner"], "tasks": [], "completed": []}
            lanes.append(lane)
        row = rows[task["id"]]
        if task["done"]:
            lane["completed"].append(task.get("title", task["id"]))
        else:
            lane["tasks"].append({"id": task["id"], "title": task.get("title", task["id"]), "start": row["start"],
                                  "finish": row["finish"], "critical": row["float_hours"] == 0,
                                  "blocked": row["blocked"]})
    start_now = [task["id"] for task in plan["tasks"] if rows[task["id"]]["start_now"]]
    blocked = [task["id"] for task in plan["tasks"] if rows[task["id"]]["blocked"]]
    deadline_margin = None if deadline_hours is None else deadline_hours - remaining
    return {"remaining_hours": remaining, "completed_count": len(done),
            "ready_count": sum(row["status"] == "ready" and not row["blocked"] for row in rows.values()),
            "blocked_count": len(blocked), "blocked_tasks": blocked, "tasks": rows,
            "deadline_hours": deadline_hours, "deadline_margin_hours": deadline_margin,
            "start_now": start_now,
            "timeline": {"span_hours": remaining, "lanes": lanes}}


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


def task_variant(task_id, plan_id, facts):
    # A venue booking and a speaker briefing can survive a change of material format.
    base, _, replacement = plan_id.partition("+")
    if base == "split" and task_id in {"venue", "host"}:
        capacity = facts["room_capacity"]
        sessions = (facts["attendees"] + capacity - 1) // capacity if capacity else None
        return ("split", sessions)
    if task_id == "venue":
        return base if base in {"backup_room", "split", "hybrid"} else "single-main-room"
    if task_id == "host":
        if replacement:
            return "hybrid+backup_host" if base == "hybrid" else replacement
        return plan_id if plan_id in {"backup_host", "split", "hybrid"} else "original-speaker-single-session"
    return plan_id


def reusable_tasks(plan_id, tasks, previous, facts, prior_facts):
    if not previous or not prior_facts:
        return set()
    changed = {key for key in facts if facts[key] != prior_facts[key]}
    # The preparation deadline affects the remaining schedule, not completed deliverables.
    changed.discard("deadline_hours")
    old = {task["id"]: task for task in previous["tasks"] if task["done"]}
    retained = set()
    for task in tasks:
        key = task["id"]
        if key not in old or task_variant(key, plan_id, facts) != task_variant(key, previous["id"], prior_facts):
            continue
        if changed.intersection(TASKS[key].watches):
            continue
        deps = set(task["dependencies"])
        if deps == set(old[key]["dependencies"]) and deps.issubset(retained):
            retained.add(key)
    return retained


def evaluate_plan(plan_id, facts, previous=None, prior_facts=None, active=None):
    plan = plan_options(facts)[plan_id]
    if active and active["id"] == plan_id:
        tasks = active["tasks"]
    else:
        tasks = schedule(plan.tasks)
        retained = reusable_tasks(plan_id, tasks, previous, facts, prior_facts)
        if retained:
            tasks = schedule(plan.tasks, retained)
        for task in tasks:
            task["done"] = task["id"] in retained
            if task["done"]:
                task["carried_from"] = previous["approved_at"]
    hours = max(task["finish"] for task in tasks)
    checks = [evaluate_rule(rule, facts) for rule in plan.rules]
    checks.append({"status": "pass" if hours <= facts["deadline_hours"] else "fail",
                   "label": "按当前排程在截止前完成", "fields": ["deadline_hours"],
                   "left": hours, "right": facts["deadline_hours"], "operator": "lte"})
    statuses = {check["status"] for check in checks}
    status = "blocked" if "fail" in statuses else "pending" if "unknown" in statuses else "feasible"
    return {"id": plan_id, "title": plan.title, "approach": plan.approach, "status": status,
            "hours": hours, "slack_hours": facts["deadline_hours"] - hours, "checks": checks, "tasks": tasks}


def affected_tasks(facts, history, comparison=None, previous_plan_id=None):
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
        if previous_plan_id == "split" and task["id"] in {"venue", "host"}:
            if task_variant(task["id"], "split", facts) != task_variant(task["id"], "split", original):
                fields.extend(key for key in ("attendees", "room_capacity") if key in changed and key not in fields)
        upstream = [key for key in task["dependencies"] if key in affected]
        if fields or upstream:
            evidence = [latest[key] for key in fields if key in latest]
            for key in upstream:
                evidence.extend(affected[key]["changes"])
            affected[task["id"]] = {"id": task["id"], "title": spec.title, "owner": spec.owner,
                                    "fields": fields, "upstream": upstream, "source": spec.source,
                                    "changes": list(dict.fromkeys(evidence))}
    return list(affected.values())


def analyze(facts, history, comparison=None, previous=None, active=None):
    prior_facts = comparison["facts"] if comparison else None
    plans = [evaluate_plan(key, facts, previous, prior_facts, active) for key in plan_options(facts)]
    order = {"feasible": 0, "pending": 1, "blocked": 2}
    plans.sort(key=lambda plan: order[plan["status"]])
    return {"catalog": {key: asdict(spec) for key, spec in FACTS.items()}, "sources": SOURCES,
            "affected": affected_tasks(facts, history, comparison, previous["id"] if previous else None), "plans": plans}
