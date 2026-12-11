import json


def clarification(question):
    return {"change_json": json.dumps({"updates": {}, "question": question}, ensure_ascii=False)}


def main(args: dict) -> dict:
    query = args.get("query", "")
    try:
        context = json.loads(args.get("context", ""))
        result = json.loads(args.get("model_result", ""))
    except (TypeError, ValueError):
        return clarification("未得到可复核的事实。请重试，或明确指出哪个条件发生了变化。")

    if not isinstance(result, dict) or not isinstance(context, dict) or not isinstance(query, str):
        return clarification("未得到可复核的事实。请明确指出哪个条件发生了变化。")
    question = result.get("question")
    if isinstance(question, str) and question.strip():
        return clarification(question.strip()[:240])
    updates = result.get("updates")
    evidence = result.get("evidence")
    if not isinstance(updates, dict) or not updates or not isinstance(evidence, dict):
        return clarification("请补充已确认的事实和对应的原始消息。")

    for key, value in updates.items():
        specification = context.get(key)
        if not isinstance(specification, dict):
            return clarification("这条消息包含无法识别的条件，请核对变更字段。")
        field_type = specification.get("type")
        numeric = isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 1_000_000
        boolean = value is None or isinstance(value, bool)
        if not ((field_type == "integer" and numeric) or (field_type == "boolean|null" and boolean)):
            return clarification("请核对条件的值和单位，提供明确的变更。")
        excerpt = evidence.get(key)
        if not isinstance(excerpt, str) or not 1 <= len(excerpt.strip()) <= 240 or excerpt not in query:
            return clarification("变更缺少可在原消息中核对的引文，请补充明确依据。")
    checked = {"updates": updates, "evidence": {key: evidence[key] for key in updates}, "question": None}
    return {"change_json": json.dumps(checked, ensure_ascii=False)}
