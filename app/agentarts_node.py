import json


def output(outcome, updates, evidence, question=None, issue=None):
    change = {"outcome": outcome, "updates": updates, "evidence": evidence, "question": question}
    if issue:
        change["issue"] = issue
    return {"change_json": json.dumps(change, ensure_ascii=False)}


def invalid(issue):
    return output("invalid", {}, {}, issue=issue)


def parse_model_result(raw):
    if not isinstance(raw, str):
        return None
    lines = raw.strip().splitlines()
    if len(lines) >= 3 and lines[0].lower() in ("```json", "```") and lines[-1] == "```":
        raw = "\n".join(lines[1:-1])
    return json.loads(raw)


def main(args: dict) -> dict:
    query = args.get("query", "")
    try:
        context = json.loads(args.get("context", ""))
        result = parse_model_result(args.get("model_result", ""))
    except (TypeError, ValueError, RecursionError):
        return invalid("input")

    if not isinstance(result, dict) or not isinstance(context, dict) or not isinstance(query, str):
        return invalid("input")
    question = result.get("question")
    updates = result.get("updates")
    evidence = result.get("evidence")
    if updates == {} and evidence == {} and isinstance(question, str) and question.strip():
        return output("clarify", {}, {}, question.strip()[:240])
    if question is not None or not isinstance(updates, dict) or not updates:
        return invalid("contract")
    if not isinstance(evidence, dict) or evidence.keys() != updates.keys():
        return invalid("evidence")

    for key, value in updates.items():
        specification = context.get(key)
        if not isinstance(specification, dict):
            return invalid("field")
        field_type = specification.get("type")
        numeric = isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 1_000_000
        boolean = value is None or isinstance(value, bool)
        if not ((field_type == "integer" and numeric) or (field_type == "boolean|null" and boolean)):
            return invalid("field")
        excerpt = evidence[key]
        if not isinstance(excerpt, str) or not excerpt.strip() or len(excerpt) > 240 or excerpt not in query:
            return invalid("evidence")
    return output("ok", updates, evidence)
