import unittest

from src.yoshino_life.media.image import jobs as image_service
from src.yoshino_life.memory.search import conversation_text


class FakeWeather:
    current = "\u5c0f\u96e8"


class FakeEngine:
    activity = "\u5728\u5b66\u6821\u4e0a\u8bfe"
    weather_engine = FakeWeather()
    current_task = {"title": "\u5728\u5b66\u6821\u4e0a\u8bfe"}

    def ensure_daily_plan(self):
        return None

    def _select_current_task(self):
        return None


class FakeCtx:
    engine = FakeEngine()


class ImageServiceTest(unittest.TestCase):
    def test_normalize_invalid_judgement_disables_image(self):
        self.assertIsNone(image_service.normalize_image_judgement(FakeCtx(), None))
        self.assertIsNone(image_service.normalize_image_judgement(FakeCtx(), "bad"))

    def test_reference_policy_maps_to_existing_files(self):
        paths = image_service.reference_paths_for_policy("miko_shrine")
        names = {path.name for path in paths}
        self.assertIn("\u5deb\u5973\u670d\u4e09\u89c6\u56fe.png", names)
        self.assertIn("\u795e\u793e.webp", names)

    def test_submit_uses_edit_when_references_exist(self):
        calls = []

        class FakeAPI:
            def __init__(self, *args, **kwargs):
                pass

            def create_edit_task(self, client_task_id, images, prompt, *, model, size):
                calls.append(("edit", list(images), prompt, model, size))
                return {"id": client_task_id, "status": "queued"}

            def create_generation_task(self, client_task_id, prompt, *, model, size):
                calls.append(("generate", [], prompt, model, size))
                return {"id": client_task_id, "status": "queued"}

        old_api = image_service.ImageAPI
        old_debug = image_service.PROMPT_DEBUG_LOG
        image_service.ImageAPI = FakeAPI
        image_service.PROMPT_DEBUG_LOG = False
        try:
            job = image_service.submit_yoshino_photo_task(
                FakeCtx(),
                source="chat",
                turn_id="turn_1",
                reply="\u7ed9\u60a8\u770b\u4e00\u773c\u73b0\u5728\u7684\u6837\u5b50\u3002",
                image_decision={
                    "should_generate": True,
                    "caption": "\u53d1\u9001\u4e86\u4e00\u5f20\u7167\u7247\uff1a\u82b3\u4e43",
                    "scene_type": "portrait",
                    "subject": "Yoshino in casual outfit",
                    "reference_policy": "casual",
                    "prompt_intent": "a gentle candid portrait",
                },
            )
        finally:
            image_service.ImageAPI = old_api
            image_service.PROMPT_DEBUG_LOG = old_debug

        self.assertEqual("edit", job["mode"])
        self.assertEqual("casual", job["reference_policy"])
        self.assertEqual("edit", calls[0][0])
        self.assertTrue(calls[0][1])

    def test_submit_uses_generation_without_references(self):
        calls = []

        class FakeAPI:
            def __init__(self, *args, **kwargs):
                pass

            def create_edit_task(self, client_task_id, images, prompt, *, model, size):
                calls.append(("edit", list(images), prompt, model, size))
                return {"id": client_task_id, "status": "queued"}

            def create_generation_task(self, client_task_id, prompt, *, model, size):
                calls.append(("generate", [], prompt, model, size))
                return {"id": client_task_id, "status": "queued"}

        old_api = image_service.ImageAPI
        old_debug = image_service.PROMPT_DEBUG_LOG
        image_service.ImageAPI = FakeAPI
        image_service.PROMPT_DEBUG_LOG = False
        try:
            job = image_service.submit_yoshino_photo_task(
                FakeCtx(),
                source="chat",
                turn_id="turn_1",
                reply="\u4eca\u5929\u7684\u5929\u5149\u5f88\u5b89\u9759\u3002",
                image_decision={
                    "should_generate": True,
                    "caption": "\u53d1\u9001\u4e86\u4e00\u5f20\u7167\u7247\uff1a\u5929\u7a7a",
                    "scene_type": "scenery",
                    "subject": "quiet evening sky",
                    "reference_policy": "none",
                    "prompt_intent": "share a quiet sky",
                },
            )
        finally:
            image_service.ImageAPI = old_api
            image_service.PROMPT_DEBUG_LOG = old_debug

        self.assertEqual("generate", job["mode"])
        self.assertEqual("none", job["reference_policy"])
        self.assertEqual("generate", calls[0][0])

    def test_prompt_preserves_specific_visual_intent(self):
        prompt = image_service._build_image_prompt(
            FakeCtx(),
            image_decision={
                "should_generate": True,
                "caption": "\u53d1\u9001\u4e86\u4e00\u5f20\u7167\u7247\uff1a\u82b3\u4e43",
                "scene_type": "portrait",
                "subject": "Yoshino",
                "reference_policy": "casual",
                "prompt_intent": "\u82b3\u4e43\u521a\u6d17\u5b8c\u6fa1\uff0c\u6e7f\u53d1\uff0c\u8eab\u7a7f\u7b80\u7ea6\u7761\u8863\uff0c\u5750\u5728\u5e8a\u8fb9\u6216\u69bb\u69bb\u7c73\u4e0a\uff0c\u9762\u5411\u955c\u5934\u9732\u51fa\u7565\u5e26\u7f9e\u6da9\u7684\u53ef\u7231\u8868\u60c5\uff0c\u623f\u95f4\u5185\u5149\u7ebf\u67d4\u548c\uff0c\u6c1b\u56f4\u79c1\u5bc6\u6e29\u99a8\u3002",
            },
        )

        self.assertIn("just after bathing", prompt)
        self.assertIn("damp hair", prompt)
        self.assertIn("simple pajamas", prompt)
        self.assertIn("edge of the bed", prompt)
        self.assertIn("tatami mat", prompt)
        self.assertIn("slightly shy", prompt)
        self.assertIn("private and warm atmosphere", prompt)
        self.assertIn("Original visual details", prompt)

    def test_chinese_prompt_is_available_for_debugging(self):
        prompt = image_service._build_image_prompt_cn(
            FakeCtx(),
            image_decision={
                "should_generate": True,
                "caption": "\u53d1\u9001\u4e86\u4e00\u5f20\u7167\u7247\uff1a\u82b3\u4e43",
                "scene_type": "portrait",
                "subject": "\u82b3\u4e43",
                "reference_policy": "casual",
                "prompt_intent": "\u82b3\u4e43\u521a\u6d17\u5b8c\u6fa1\uff0c\u6e7f\u53d1\uff0c\u8eab\u7a7f\u7b80\u7ea6\u7761\u8863\uff0c\u5750\u5728\u5e8a\u8fb9\u6216\u69bb\u69bb\u7c73\u4e0a\uff0c\u9762\u5411\u955c\u5934\u9732\u51fa\u7565\u5e26\u7f9e\u6da9\u7684\u53ef\u7231\u8868\u60c5\uff0c\u623f\u95f4\u5185\u5149\u7ebf\u67d4\u548c\uff0c\u6c1b\u56f4\u79c1\u5bc6\u6e29\u99a8\u3002",
            },
        )

        self.assertIn("\u3010\u5fc5\u987b\u4f53\u73b0\u7684\u89c6\u89c9\u610f\u56fe\u3011", prompt)
        self.assertIn("\u521a\u6d17\u5b8c\u6fa1", prompt)
        self.assertIn("\u6e7f\u53d1", prompt)
        self.assertIn("\u7b80\u7ea6\u7761\u8863", prompt)

    def test_image_caption_is_not_rendered_as_assistant_speech(self):
        text = conversation_text({
            "user": "\u53d1\u4e00\u5f20\u7167\u7247\u7ed9\u6211",
            "assistant": "\u90a3\u3001\u90a3\u53ea\u53d1\u4e00\u5f20\u54e6\u3002",
            "image_caption": "\u82b3\u4e43\u7a7f\u7740\u7761\u8863\u5750\u5728\u5e8a\u8fb9\u81ea\u62cd\u3002",
        })

        self.assertIn("\u82b3\u4e43\uff1a\u90a3\u3001\u90a3\u53ea\u53d1\u4e00\u5f20\u54e6\u3002", text)
        self.assertIn("\u3010\u7cfb\u7edf\u8bb0\u5f55\uff1a\u82b3\u4e43\u968f\u540e\u53d1\u9001\u4e86\u4e00\u5f20\u56fe\u7247", text)
        self.assertNotIn("\u82b3\u4e43\uff1a\u82b3\u4e43\u7a7f\u7740\u7761\u8863", text)


if __name__ == "__main__":
    unittest.main()
