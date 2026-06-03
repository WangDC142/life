import unittest

import life_orchestrator as orchestrator_module
from life_orchestrator import LifeOrchestrator


DAY = "06\u670802\u65e5"
NORMAL = "\u901a\u5e38"
HOLIDAY = "\u5047\u671f"
SUNNY = "\u6674"


class DailyPlannerTest(unittest.TestCase):
    def setUp(self):
        self._orig_get_game_time = orchestrator_module.get_game_time
        orchestrator_module.get_game_time = lambda: (DAY, 12, 0, "12:00")

    def tearDown(self):
        orchestrator_module.get_game_time = self._orig_get_game_time

    def _task(self, task_id, title, start, end, category, interruptible=True):
        return {
            "id": task_id,
            "title": title,
            "start": start,
            "end": end,
            "category": category,
            "interruptible": interruptible,
        }

    def _base_plan(self, *, is_weekend=False):
        tasks = [
            self._task("sleep", "就寝中", "00:00", "05:50", "rest", False),
            self._task("wake", "起床洗漱", "05:50", "06:30", "home"),
            self._task("breakfast_school", "吃早饭并准备上学", "06:30", "08:00", "home"),
        ]
        if not is_weekend:
            tasks.extend([
                self._task("school_morning", "在学校上课", "08:00", "12:00", "school", False),
                self._task("lunch_free", "午饭和午休的自由时间", "12:00", "14:00", "free"),
                self._task("school_afternoon", "下午课程和社团", "14:00", "17:00", "school", False),
                self._task("return_shrine", "放学回神社", "17:00", "17:40", "commute"),
            ])
        else:
            tasks.extend([
                self._task("morning_free", "雨后整理房间", "08:00", "11:30", "home"),
                self._task("lunch_home", "在家吃午饭", "11:30", "12:30", "home"),
                self._task("afternoon_free", "安静练习神乐舞", "12:30", "16:30", "practice"),
            ])
        tasks.extend([
            self._task("shrine_duty", "处理神社事务", "17:40", "18:20", "shrine"),
            self._task("practice", "练习神乐舞", "18:20", "18:50", "practice"),
            self._task("dinner", "吃晚饭", "18:50", "19:40", "home"),
            self._task("study", "整理笔记", "19:40", "21:00", "study"),
            self._task("night_private", "洗澡后休息", "21:00", "22:30", "private"),
            self._task("sleep_night", "就寝中", "22:30", "24:00", "rest", False),
        ])
        return {
            "theme": "AI day",
            "tone": "free",
            "main_goal": "live naturally",
            "planner_reason": "test",
            "tasks": tasks,
        }

    def test_school_day_keeps_fixed_school_slots(self):
        orch = LifeOrchestrator()
        plan = self._base_plan()
        orch.prepare_plan(
            DAY,
            source="daily_planner",
            daily_plan=plan,
            overwrite=True,
            is_weekend=False,
            school_period=NORMAL,
        )
        snap = orch.build_today(force_rebuild=True, is_weekend=False, school_period=NORMAL, weather=SUNNY)
        by_id = {task["id"]: task for task in snap.tasks}

        self.assertEqual("daily_planner", snap.generation_source)
        self.assertEqual(("08:00", "12:00"), (by_id["school_morning"]["start"], by_id["school_morning"]["end"]))
        self.assertEqual(("14:00", "17:00"), (by_id["school_afternoon"]["start"], by_id["school_afternoon"]["end"]))
        self.assertEqual(("12:00", "14:00"), (by_id["lunch_free"]["start"], by_id["lunch_free"]["end"]))
        self.assertEqual(len(snap.tasks), len({task["id"] for task in snap.tasks}))

    def test_invalid_school_slot_falls_back(self):
        orch = LifeOrchestrator()
        plan = self._base_plan()
        for task in plan["tasks"]:
            if task["id"] == "school_morning":
                task["start"] = "08:10"

        prepared = orch.prepare_plan(
            DAY,
            source="daily_planner",
            daily_plan=plan,
            overwrite=True,
            is_weekend=False,
            school_period=NORMAL,
        )

        self.assertEqual("rule_fallback", prepared["source"])
        self.assertIn("fixed school slot moved: school_morning", orch.planner_validation_errors)

    def test_commitment_is_fulfilled_when_ai_plan_is_applied(self):
        orch = LifeOrchestrator()
        orch.add_future_commitment(DAY, "return_shrine", "Go Cafe", "Detail")
        plan = self._base_plan()
        commitment = orch.future_commitments[0]
        for task in plan["tasks"]:
            if task["id"] == "return_shrine":
                task["title"] = "Go Cafe"
                task["commitment_id"] = commitment.id

        orch.prepare_plan(
            DAY,
            source="daily_planner",
            daily_plan=plan,
            overwrite=True,
            is_weekend=False,
            school_period=NORMAL,
        )
        self.assertFalse(commitment.fulfilled)

        snap = orch.build_today(force_rebuild=True, is_weekend=False, school_period=NORMAL, weather=SUNNY)

        self.assertEqual("daily_planner", snap.generation_source)
        self.assertTrue(commitment.fulfilled)

    def test_weekend_does_not_require_school_slots(self):
        orch = LifeOrchestrator()
        plan = self._base_plan(is_weekend=True)

        orch.prepare_plan(
            DAY,
            source="daily_planner",
            daily_plan=plan,
            overwrite=True,
            is_weekend=True,
            school_period=HOLIDAY,
        )
        snap = orch.build_today(force_rebuild=True, is_weekend=True, school_period=HOLIDAY, weather=SUNNY)

        self.assertEqual("daily_planner", snap.generation_source)
        self.assertFalse(any(task["id"] in {"school_morning", "school_afternoon"} for task in snap.tasks))

    def test_minimal_task_fields_are_normalized(self):
        orch = LifeOrchestrator()
        plan = self._base_plan()
        orch.prepare_plan(
            DAY,
            source="daily_planner",
            daily_plan=plan,
            overwrite=True,
            is_weekend=False,
            school_period=NORMAL,
        )
        snap = orch.build_today(force_rebuild=True, is_weekend=False, school_period=NORMAL, weather=SUNNY)
        task = snap.tasks[0]

        self.assertEqual("daily_planner", snap.generation_source)
        self.assertIn("private_thoughts", task)
        self.assertIn("event_pool", task)
        self.assertEqual("planned", task["status"])

    def test_missing_sleep_falls_back(self):
        orch = LifeOrchestrator()
        plan = self._base_plan()
        plan["tasks"] = [task for task in plan["tasks"] if "sleep" not in task["id"]]

        prepared = orch.prepare_plan(
            DAY,
            source="daily_planner",
            daily_plan=plan,
            overwrite=True,
            is_weekend=False,
            school_period=NORMAL,
        )

        self.assertEqual("rule_fallback", prepared["source"])
        self.assertIn("sleep slot missing", orch.planner_validation_errors)

    def test_missing_meal_falls_back(self):
        orch = LifeOrchestrator()
        plan = self._base_plan()
        plan["tasks"] = [
            task for task in plan["tasks"]
            if not any(word in task["id"] for word in ("breakfast", "lunch", "dinner"))
        ]

        prepared = orch.prepare_plan(
            DAY,
            source="daily_planner",
            daily_plan=plan,
            overwrite=True,
            is_weekend=False,
            school_period=NORMAL,
        )

        self.assertEqual("rule_fallback", prepared["source"])
        self.assertIn("meal slot missing", orch.planner_validation_errors)


if __name__ == "__main__":
    unittest.main()
