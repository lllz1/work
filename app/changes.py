import re
import unicodedata
from dataclasses import dataclass, field

from .case import FACTS


class ChangeError(ValueError):
    pass


class ClarificationNeeded(ChangeError):
    def __init__(self, message, *, workflow_run=None, outcome=None):
        super().__init__(message)
        self.workflow_run = workflow_run or {}
        self.outcome = outcome


@dataclass(frozen=True)
class ChangeProposal:
    updates: dict
    quotes: dict = field(default_factory=dict)
    workflow_run: dict = field(default_factory=dict)


NUMBER = r"(\d{1,7}|一|两|二|三|四|五|六|七|八|九|十)"
CHINESE_NUMBERS = {char: value for value, char in enumerate("零一二三四五六七八九十")}
CHINESE_NUMBERS["两"] = 2
NUMERIC_FIELDS = {
    "attendees": (rf"(?:报名人数|已报名|报名者共)\s*(?:改为|增至|降至|为|共|[:：])?\s*{NUMBER}\s*人",),
    "room_capacity": (rf"(?:主场地|主会场|场地)(?:(?:观众)?限额|容量|最多(?:容纳)?|可容纳)?\s*(?:改为|降为|降至|恢复为|变成|为|[:：])?\s*{NUMBER}\s*(?:名观众|人)",),
    "room_slots": (rf"(?:主场地|主会场|场地)\s*(?:还剩|剩余|只剩|最多|只能安排|可用)\s*{NUMBER}\s*场",),
    "host_slots": (rf"(?:原)?主讲人\s*(?:只能讲|只能上|可讲|最多讲|能讲|只讲|可用)\s*{NUMBER}\s*场",),
    "backup_room_capacity": (rf"(?:备用场地|备用会场)(?:最多容纳|容量为|限额为|可容纳|限额)\s*{NUMBER}\s*(?:名观众|人)",),
    "online_capacity": (rf"(?:线上名额|直播名额)\s*(?:改为|为|[:：])?\s*{NUMBER}\s*人",),
    "deadline_hours": (rf"(?:只剩|还剩|剩余|缩短到|距离截止|最多|限时)\s*{NUMBER}\s*小时",),
}
BOOLEAN_FIELDS = {
    "backup_room_ready": (r"(?:备用场地|备用会场)\s*(?:已经|已)?(?:确认|订好|落实|可用)",
                          r"(?:备用场地|备用会场)\s*(?:取消|不可用|不能使用|无法预约)"),
    "backup_host_ready": (r"(?:替补主讲|替补|备用主讲)(?:人)?\s*(?:已经|已)?(?:确认|落实|可到场)",
                          r"(?:替补主讲|替补|备用主讲)(?:人)?\s*(?:取消|不能到场|不可用|退出)"),
    "stream_ready": (r"直播(?:设备和人员|设备|人员)?\s*(?:已经|已)?(?:就绪|可用|到位)",
                     r"直播(?:设备和人员|设备|人员)?\s*(?:不可用|没到位|出故障|取消)"),
    "digital_allowed": (r"(?:允许|可以)\s*(?:改用|使用)?电子物料", r"(?:不允许|禁止|不能)\s*(?:改用|使用)?电子物料"),
}


def validate_updates(updates):
    if not isinstance(updates, dict):
        raise ChangeError("变更结果应当是字段和值组成的对象。")
    validated = {}
    for key, value in updates.items():
        if key not in FACTS:
            raise ChangeError(f"无法处理未知的变更字段：{key}。")
        fact = FACTS[key]
        if fact.unit:
            valid = type(value) is int and 0 <= value <= 1_000_000
        else:
            valid = value is None or type(value) is bool
        if not valid:
            raise ChangeError(f"「{fact.label}」的值不符合允许范围。")
        validated[key] = value
    if not validated:
        raise ChangeError("没有识别到确定的变更。可以选一条示例，或明确说明哪项条件改成了什么。")
    return validated


def read_local(query, facts):
    del facts
    query = unicodedata.normalize("NFKC", query)
    # Keep the confirmed destination in statements such as “主场地从200人降到80人”.
    query = re.sub(
        r"(?:从|由)?\s*\d+\s*(人|小时|场)\s*(?:降到|降至|缩至|缩到|调整为|改为|增至|升至|变为)\s*(\d+)\s*\1",
        r"\2\1", query,
    )
    updates = {}
    candidates = {key: set() for key in NUMERIC_FIELDS | BOOLEAN_FIELDS}
    sentences = re.findall(r"([^。;!?\n]+)([。;!?\n]*)", query)
    clauses = (clause for sentence, ending in sentences if "?" not in ending for clause in sentence.split(","))
    for clause in clauses:
        if re.search(r"未定|尚未确定|如果|要不|建议|计划|考虑|预计|可能|也许|待确认|不确定|尚未确认|未确认|未落实", clause):
            continue
        for key, patterns in NUMERIC_FIELDS.items():
            for pattern in patterns:
                for match in re.finditer(pattern, clause):
                    if key != "room_capacity" or not clause[max(0, match.start() - 2):match.start()].endswith("备用"):
                        raw = match.group(1)
                        candidates[key].add(int(raw) if raw.isascii() else CHINESE_NUMBERS[raw])
        if re.search(r"(?:原)?主讲人\s*(?:临时|已)?\s*(?:退出|取消分享|无法到场|不能到场)", clause):
            candidates["host_slots"].add(0)
        for key, (positive, negative) in BOOLEAN_FIELDS.items():
            if re.search(negative, clause):
                candidates[key].add(False)
            elif re.search(positive, clause):
                candidates[key].add(True)

    for key, values in candidates.items():
        if len(values) > 1:
            raise ChangeError(f"这条消息给出了多个「{FACTS[key].label}」的值，请明确最终值。")
        if values:
            updates[key] = values.pop()
    return validate_updates(updates)
