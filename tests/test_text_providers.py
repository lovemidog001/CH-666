"""Offline tests for story completion parsing and provider failures."""
import importlib.util
import json
import os
from pathlib import Path
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("pipeline_main", ROOT / "scripts" / "main.py")
pipeline = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pipeline)

STORY = {"title": "測試", "content": "<p>故事</p>"}


class TextProviderTests(unittest.TestCase):
    def test_story_json_formats(self):
        raw = json.dumps(STORY, ensure_ascii=False)
        for value in (raw, "```json\n" + raw + "\n```",
                      json.dumps(raw), json.dumps({"story": STORY}),
                      json.dumps([STORY]), "結果如下\n" + raw + "\n完成"):
            with self.subTest(value=value):
                self.assertEqual(pipeline.parse_json(value), STORY)

    def test_rejects_non_story(self):
        for value in ("null", "[]", '"hello"', '{"error":"failed"}'):
            self.assertIsNone(pipeline.parse_json(value))

    def test_visual_brief_is_not_required_to_be_a_story(self):
        brief = {"images": [{"kind": "cover", "scene": "A dark room"}]}
        self.assertEqual(pipeline.parse_json(json.dumps(brief), story_required=False), brief)

    @mock.patch.dict(os.environ, {"NVIDIA_API_KEY": "test"})
    @mock.patch.object(pipeline.requests, "post")
    def test_404_does_not_retry(self, post):
        post.return_value.status_code = 404
        with self.assertRaisesRegex(RuntimeError, "HTTP 404"):
            pipeline.call_provider("nvidia", "prompt", "system")
        self.assertEqual(post.call_count, 1)

    @mock.patch.dict(os.environ, {"AGNES_API_KEY": "test"})
    @mock.patch.object(pipeline.time, "sleep")
    @mock.patch.object(pipeline.requests, "post")
    def test_invalid_response_retries(self, post, sleep):
        first = mock.Mock(status_code=200)
        first.json.return_value = {"choices": [{"message": {"content": "[]"}}]}
        second = mock.Mock(status_code=200)
        second.json.return_value = {"choices": [{"message": {"content": json.dumps(STORY)}}]}
        post.side_effect = [first, second]
        story, _ = pipeline.call_provider("agnes", "prompt", "system")
        self.assertEqual(story, STORY)
        self.assertEqual(post.call_count, 2)
        sleep.assert_called_once()

    @mock.patch.dict(os.environ, {"AGNES_API_KEY": "test", "AGNES_MODEL": ""})
    @mock.patch.object(pipeline.requests, "post")
    def test_truncation_increases_budget(self, post):
        first = mock.Mock(status_code=200)
        first.json.return_value = {"choices": [{"finish_reason": "length"}]}
        second = mock.Mock(status_code=200)
        second.json.return_value = {"choices": [{"message": {"content": json.dumps(STORY)}}]}
        budgets = []
        responses = iter([first, second])

        def respond(*args, **kwargs):
            budgets.append((kwargs["json"]["max_tokens"], kwargs["json"]["model"]))
            return next(responses)

        post.side_effect = respond
        self.assertEqual(pipeline.call_provider("agnes", "prompt", "system")[0], STORY)
        self.assertEqual(budgets, [(16384, "agnes-3.0-flash"), (32768, "agnes-3.0-flash")])


if __name__ == "__main__":
    unittest.main()
