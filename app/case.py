from dataclasses import dataclass


@dataclass(frozen=True)
class Fact:
    label: str
    value: int | bool | None
    unit: str = ""


@dataclass(frozen=True)
class Task:
    title: str
    owner: str
    hours: int
    source: str
    watches: tuple[str, ...] = ()
    after: tuple[str, ...] = ()


@dataclass(frozen=True)
class Rule:
    left: tuple[str, ...]
    operator: str
    right: int | bool | str
    label: str
    combine: str = "sum"


@dataclass(frozen=True)
class Plan:
    title: str
    approach: str
    tasks: tuple[str, ...]
    rules: tuple[Rule, ...]


TITLE = "校园创客开放日"
DESCRIPTION = "面向校内同学的创客作品体验、主讲分享与现场签到。"

FACTS = {
    "attendees": Fact("报名人数", 160, "人"),
    "room_capacity": Fact("主场地观众限额", 200, "人"),
    "room_slots": Fact("主场地剩余场次", 2, "场"),
    "host_slots": Fact("主讲人可讲场次", 2, "场"),
    "backup_room_ready": Fact("备用场地已确认", None),
    "backup_room_capacity": Fact("备用场地观众限额", 220, "人"),
    "backup_host_ready": Fact("替补主讲已确认", None),
    "stream_ready": Fact("直播设备和人员可用", True),
    "online_capacity": Fact("线上名额", 100, "人"),
    "digital_allowed": Fact("可使用电子物料", True),
    "deadline_hours": Fact("距准备截止", 48, "小时"),
}

SOURCES = {
    "registration": {"label": "报名表", "text": "已报名 160 人。签到名单按最终参与方式或场次生成。", "facts": ("attendees",)},
    "venue": {"label": "场地登记", "text": "主会场限额 200 名观众，留有两个时段。备用场地可容纳 220 人，预约待确认。", "facts": ("room_capacity", "room_slots", "backup_room_ready", "backup_room_capacity")},
    "hosts": {"label": "人员排期", "text": "原主讲人预留两场。替补人选已列出，档期待确认。", "facts": ("host_slots", "backup_host_ready")},
    "production": {"label": "执行与物料表", "text": "准备工作原定 48 小时内完成。允许改用电子物料。已落实直播设备和人员，线上有 100 个名额。", "facts": ("deadline_hours", "digital_allowed", "stream_ready", "online_capacity")},
    "notices": {"label": "筹备群 · 已发通知", "text": "已发送原版活动通知，列明主会场、主讲人及统一的签到时间。", "facts": ()},
}

TASKS = {
    "venue": Task("确认场地和场次", "场务组", 2, "venue", ("room_capacity", "room_slots", "backup_room_ready", "backup_room_capacity")),
    "host": Task("确认主讲与主持流程", "活动组", 2, "hosts", ("host_slots", "backup_host_ready")),
    "stream": Task("完成直播联调", "技术组", 4, "production", ("stream_ready", "online_capacity")),
    "registration": Task("更新报名分配表", "报名组", 2, "registration", ("attendees", "deadline_hours"), ("venue", "host", "stream")),
    "notice": Task("重发活动通知", "宣传组", 2, "notices", (), ("registration",)),
    "print": Task("重做并印制物料", "宣传组", 5, "production", ("deadline_hours", "digital_allowed"), ("registration",)),
    "digital": Task("更新电子物料", "宣传组", 1, "production", ("deadline_hours", "digital_allowed"), ("registration",)),
    "checkin": Task("核对签到名单", "报名组", 2, "registration", (), ("registration",)),
}

ORIGINAL_TASKS = ("venue", "host", "registration", "notice", "print", "checkin")
CAPACITY = Rule(("room_capacity",), "gte", "attendees", "主场地需容纳全部报名者")
HOST = Rule(("host_slots",), "gte", 1, "原主讲人需能讲一场")
ORIGINAL_VENUE = Rule(("room_slots",), "gte", 1, "主场地至少可用一场")
DIGITAL = Rule(("digital_allowed",), "eq", True, "策划允许改用电子物料")

PLANS = {
    "original": Plan("维持原方案", "单场线下，沿用纸质物料。", ORIGINAL_TASKS, (CAPACITY, HOST, ORIGINAL_VENUE)),
    "split": Plan("线下分场", "按场地和主讲时段拆分报名，再分别通知。", ORIGINAL_TASKS[:-2] + ("digital", "checkin"), (
        Rule(("room_capacity",), "lt", "attendees", "当前单场需有容量缺口"),
        Rule(("room_capacity", "room_slots"), "gte", "attendees", "场地可用时段需覆盖所有报名者", "product"),
        Rule(("room_capacity", "host_slots"), "gte", "attendees", "主讲人可讲场次需覆盖所有报名者", "product"), DIGITAL)),
    "backup_room": Plan("更换大场地", "转移到备用场地，保留单场分享。", ORIGINAL_TASKS, (
        Rule(("backup_room_ready",), "eq", True, "需确认备用场地可以改订"),
        Rule(("backup_room_capacity",), "gte", "attendees", "备用场地需覆盖报名人数"), HOST)),
    "hybrid": Plan("现场加线上直播", "保留一场线下分享，超出限额的报名者可转为线上。", (
        "venue", "host", "stream", "registration", "notice", "digital", "checkin"), (
        Rule(("room_capacity",), "gte", 1, "线下分享至少需要一个现场名额"),
        Rule(("room_capacity",), "lt", "attendees", "当前单场需有容量缺口"),
        Rule(("room_capacity", "online_capacity"), "gte", "attendees", "线下限额与线上名额之和需覆盖报名人数"),
        Rule(("stream_ready",), "eq", True, "直播设备和人员需就绪"), HOST, ORIGINAL_VENUE, DIGITAL)),
    "backup_host": Plan("启用替补主讲", "更换主讲人员，并更新流程与活动通知。", ORIGINAL_TASKS, (
        Rule(("host_slots",), "eq", 0, "原主讲人已退出"),
        Rule(("backup_host_ready",), "eq", True, "需确认替补主讲档期"), CAPACITY, ORIGINAL_VENUE)),
    "digital": Plan("改用电子物料", "保留单场线下形式，减少印刷环节的准备时间。", (
        "venue", "host", "registration", "notice", "digital", "checkin"), (
        Rule(("deadline_hours",), "lt", 11, "准备时间短于原方案排程"), CAPACITY, HOST, ORIGINAL_VENUE, DIGITAL)),
}

SAMPLES = (
    {"label": "场地限额缩水", "text": "场地通知：主场地最多容纳80人。"},
    {"label": "主讲人只能讲一场", "text": "主讲人只能讲一场，另一场时间有冲突。"},
    {"label": "关键人员退出", "text": "原主讲人临时退出，替补主讲已确认。"},
    {"label": "准备截止提前", "text": "截止提前，只剩8小时完成准备。"},
    {"label": "补充备用场地证据", "text": "备用场地已确认，可以改订。"},
    {"label": "场地与主讲同时变更", "text": "主场地最多容纳80人。原主讲人退出，替补主讲已确认。"},
)


def plan_options(facts):
    options = dict(PLANS)
    venue_shortage = facts["room_capacity"] < facts["attendees"]
    if facts["host_slots"] or (not venue_shortage and facts["room_slots"] > 0):
        return options
    # A confirmed substitute covers one session. Split delivery needs separate availability.
    substitute = Rule(("backup_host_ready",), "eq", True, "替补主讲需确认这一场档期")
    for key in ("backup_room", "hybrid"):
        base = PLANS[key]
        options[key + "+backup_host"] = Plan(
            base.title + "并启用替补主讲", base.approach + "由已确认档期的替补主讲承担分享。",
            base.tasks, tuple(substitute if rule == HOST else rule for rule in base.rules),
        )
    return options
