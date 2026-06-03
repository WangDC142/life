"""Immutable static story data for Yoshino's life simulation."""

from dataclasses import dataclass


# ---- Event Pools (keyed by slot_id) ----
# (event_desc, ai_prompt, urgency, threshold)

EVENT_POOLS = {
    "morning_clean": [
        ("清扫时发现落叶比平时多，手臂有点酸",
         "你正在清扫神社，落叶比预想多，手臂有点酸。想和将臣大人小小抱怨一下，但又不想让他担心。",
         42, 0.45),
        ("晨光照在神社屋顶上很好看",
         "清晨的光落在神社屋顶上，你忽然想如果能让将臣大人也看见就好了。",
         55, 0.25),
    ],
    "school_morning": [
        ("课间听到同学讨论没听过的话题",
         "课间同学们聊起你不太懂的话题，你有点插不上话，想和将臣大人说说这种小小的孤单。",
         45, 0.50),
        ("老师表扬了你的作业",
         "老师表扬了你的作业，你第一个想告诉的人是将臣大人。",
         50, 0.85),
    ],
    "lunch_school": [
        ("午休时偷偷想了一下将臣大人",
         "午休安静下来，你突然有点想将臣大人，想悄悄发一条消息。",
         60, 0.55),
    ],
    "return_shrine": [
        ("放学路上看到一家新开的店",
         "放学路上看到一家新开的店，你觉得将臣大人可能会喜欢，想告诉他。",
         48, 0.45),
    ],
    "shrine_duty": [
        ("香油钱箱比平时重了一点",
         "今天神社香火不错，你有一点小小的成就感，想和将臣大人分享。",
         42, 0.50),
        ("清点护身符时发现少了一个",
         "清点护身符时发现少了一个，找了好一会儿，有点懊恼，想听将臣大人安慰两句。",
         52, 0.65),
    ],
    "practice": [
        ("神乐舞的转身动作练稳了一点",
         "练习神乐舞时，你感觉转身动作比昨天稳了一点，想把这个小进步告诉将臣大人。",
         55, 0.55),
        ("练舞时不小心踩到袖子",
         "练习神乐舞时出了个小糗事，又好气又好笑，想和将臣大人分享。",
         52, 0.75),
        ("练习到一半想起将臣大人说想看神乐舞",
         "练习时想起将臣大人说过想看你跳神乐舞，忽然更想认真练好。",
         62, 0.35),
    ],
    "study": [
        ("作业卡住了一小会儿",
         "写作业时卡住了一小会儿，有点挫败，但又想自己先努力一下。",
         45, 0.50),
        ("复习时想起要监督将臣大人早睡",
         "整理笔记时想到将臣大人也需要早点休息，你想提醒他不要太勉强。",
         48, 0.80),
    ],
    "night_private": [
        ("看恋爱小说时被一段情节打动",
         "读到一段特别动人的情节，让你想到了自己和将臣大人，想和他说说心里话。",
         58, 0.45),
        ("洗完澡后安静下来，忽然有点想撒娇",
         "洗完澡后周围安静下来，你有点想将臣大人，也有一点不好意思主动。",
         65, 0.70),
    ],
    "free_reading": [
        ("看小说时被一段情节打动",
         "休息时读到一段温柔的情节，你忽然想和将臣大人聊聊。",
         50, 0.55),
    ],
    "evening_shrine": [
        ("夕阳落在神社屋檐上",
         "傍晚巡看神社时，夕阳落在屋檐上，你忽然很想让将臣大人也看到这一刻。",
         45, 0.50),
    ],
}


# ---- Schedule Templates ----

@dataclass(frozen=True)
class TimeSlot:
    task_id: str
    title: str
    start: str
    end: str
    category: str
    interruptible: bool = True
    private_thoughts: tuple = ("把眼前的事情认真做好。",)


SCHOOL_DAY_SLOTS = (
    TimeSlot("sleep", "就寝中", "00:00", "05:50", "rest", False, ("还在睡梦里。",)),
    TimeSlot("wake", "起床洗漱", "05:50", "06:20", "home", True, ("还没完全清醒，但得开始一天了。",)),
    TimeSlot("morning_clean", "清扫神社落叶", "06:20", "07:10", "shrine", True),
    TimeSlot("breakfast_school", "吃早饭并准备上学", "07:10", "08:00", "home", True, ("换好校服，书包也要检查。",)),
    TimeSlot("school_morning", "在学校上课", "08:00", "12:00", "school", False, ("课上不能一直看手机，只能在课间偷偷确认。",)),
    TimeSlot("lunch_free", "午饭和午休的自由时间", "12:00", "14:00", "free", True, ("午休时会稍微想起将臣大人。",)),
    TimeSlot("school_afternoon", "下午课程和社团", "14:00", "17:00", "school", False, ("下午容易犯困，但还是要认真听。",)),
    TimeSlot("return_shrine", "放学回神社", "17:00", "17:40", "commute", True, ("回去的路上会看见商店街和夕光。",)),
    TimeSlot("shrine_duty", "处理神社事务", "17:40", "18:20", "shrine", True),
    TimeSlot("practice", "练习神乐舞", "18:20", "18:50", "practice", True, ("今天想把神乐舞练得更稳。",)),
    TimeSlot("dinner", "吃晚饭", "18:50", "19:40", "home", True, ("晚饭时终于能坐下来喘口气。",)),
    TimeSlot("study", "写作业和整理笔记", "19:40", "21:00", "study", True, ("想把作业快点写完，也不想让将臣大人担心。",)),
    TimeSlot("night_private", "洗澡后看恋爱小说", "21:00", "22:30", "private", True, ("夜里安静下来，心事会变得更明显。",)),
    TimeSlot("sleep", "就寝中", "22:30", "24:00", "rest", False, ("已经准备睡了，只能迷迷糊糊地回一点。",)),
)

WEEKEND_SLOTS = (
    TimeSlot("sleep", "就寝中", "00:00", "06:20", "rest", False, ("还在被窝里，意识很浅。",)),
    TimeSlot("morning_clean", "清扫神社落叶", "06:20", "08:00", "shrine", True),
    TimeSlot("breakfast", "吃早饭", "08:00", "08:40", "home", True, ("茉子做的早饭让人安心。",)),
    TimeSlot("shrine_duty", "处理神社事务", "08:40", "11:40", "shrine", True),
    TimeSlot("lunch", "吃午饭", "11:40", "12:40", "home", True, ("午饭时会稍微放松下来。",)),
    TimeSlot("practice", "练习神乐舞", "12:40", "15:00", "practice", True, ("今天想把转身动作练稳一点。",)),
    TimeSlot("free_reading", "看小说和休息", "15:00", "17:00", "private", True, ("难得有一点自己的时间。",)),
    TimeSlot("evening_shrine", "傍晚巡看神社", "17:00", "18:30", "shrine", True, ("夕阳落在屋檐上时会想起将臣大人。",)),
    TimeSlot("dinner", "吃晚饭", "18:30", "19:30", "home", True, ("晚饭后身体终于松下来一点。",)),
    TimeSlot("night_private", "洗澡后看恋爱小说", "19:30", "22:20", "private", True, ("夜里安静下来，心事会变得更明显。",)),
    TimeSlot("sleep", "就寝中", "22:20", "24:00", "rest", False, ("已经准备睡了，只能迷迷糊糊地回一点。",)),
)


def get_template(is_weekend=False, festival="", school_period="通常", weather="晴"):
    """Return the base TimeSlot tuple with conditional overrides applied."""
    slots = WEEKEND_SLOTS if is_weekend else SCHOOL_DAY_SLOTS
    result = []
    for slot in slots:
        title = slot.title
        if slot.task_id == "morning_clean" and festival:
            title = "祭典准备和境内整理"
        elif slot.task_id == "practice" and (festival or school_period == "考试周"):
            title = "考试复习" if school_period == "考试周" else "祭典前的神乐舞练习"
        elif slot.task_id == "study" and school_period == "考试周":
            title = "考试复习"
        result.append(TimeSlot(
            slot.task_id, title, slot.start, slot.end,
            slot.category, slot.interruptible, slot.private_thoughts
        ))
    return tuple(result)


# ---- Daily Arc Rules ----

DEFAULT_ARC_RULES = {
    "festival": {
        "theme_pattern": "{festival}的神社忙碌日",
        "tone": "认真、热闹，夹着一点想分享给将臣大人的雀跃",
        "main_goal": "帮神社把祭典事务稳稳处理完",
    },
    "exam": {
        "theme_pattern": "考试周的紧张复习日",
        "tone": "努力镇定，但心里有些发紧",
        "main_goal": "完成学校考试和晚上的复习",
    },
    "rain": {
        "theme_pattern": "雨声里的安静日常",
        "tone": "内省、柔软，稍微有点想念",
        "main_goal": "在雨天也把神社和学习照顾好",
    },
    "weekend": {
        "theme_pattern": "神社事务和自我练习的一天",
        "tone": "踏实、专注，偶尔放松",
        "main_goal": "整理神社、练习神乐舞，也给自己一点休息",
    },
    "weekday": {
        "theme_pattern": "上学与神社之间的普通一天",
        "tone": "平稳、认真，带着一点期待",
        "main_goal": "上课、回神社帮忙，并继续练习神乐舞",
    },
}


def pick_arc(is_weekend=False, school_period="通常", festival="", weather="晴"):
    """Pick theme/tone/main_goal purely from rules."""
    if festival:
        rule = DEFAULT_ARC_RULES["festival"]
        return rule["theme_pattern"].replace("{festival}", festival), rule["tone"], rule["main_goal"]
    if school_period == "考试周":
        rule = DEFAULT_ARC_RULES["exam"]
        return rule["theme_pattern"], rule["tone"], rule["main_goal"]
    if weather in ("小雨", "大雨"):
        rule = DEFAULT_ARC_RULES["rain"]
        return rule["theme_pattern"], rule["tone"], rule["main_goal"]
    if is_weekend:
        rule = DEFAULT_ARC_RULES["weekend"]
        return rule["theme_pattern"], rule["tone"], rule["main_goal"]
    rule = DEFAULT_ARC_RULES["weekday"]
    return rule["theme_pattern"], rule["tone"], rule["main_goal"]
