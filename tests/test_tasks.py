import os
import json
import unittest
from unittest.mock import MagicMock, patch
from visual_lector.tasks.extract import extract_page
from visual_lector.tasks.lector import get_lector_compute_func
from visual_lector.tasks.watchmen import get_watchmen_compute_func
from visual_lector.tasks.synctex import synctex_task

class TestTasks(unittest.TestCase):
    def setUp(self):
        self.extract_data = {
            "boxes": [
                {"box_id": 1, "bbox": [10, 10, 50, 20], "sync_point": [30, 15], "text": "Hello World"}
            ],
            "image_b64": "fake_base64",
            "page_num": 1,
            "pdf_path": "fake.pdf"
        }
        self.prompt_data = {
            "system_prompt": "You are a lector.",
            "output_format_prompt": "Output JSON."
        }

    def test_lector_task_success(self):
        # Mock OpenAI Client
        mock_client = MagicMock()
        mock_response = MagicMock()
        mock_choice = MagicMock()
        mock_choice.message.content = json.dumps({
            "findings": [{"issue": "Found an error", "box_id": 1, "page": 1}]
        })
        mock_response.choices = [mock_choice]
        mock_response.usage = MagicMock(prompt_tokens=10, completion_tokens=10)
        mock_client.chat.completions.create.return_value = mock_response

        # Factory that returns the mock client
        client_factory = lambda: mock_client

        # Get compute func for 'technical'
        compute_func = get_lector_compute_func("technical", client_factory)
        
        result = compute_func(None, self.extract_data, self.prompt_data)
        
        self.assertEqual(result["lector_type"], "technical")
        self.assertEqual(len(result["findings"]), 1)
        self.assertEqual(result["findings"][0]["issue"], "Found an error")
        self.assertEqual(result["usage"]["prompt_tokens"], 10)

    def test_lector_task_different_types(self):
        mock_client = MagicMock()
        mock_choice = MagicMock()
        mock_choice.message.content = json.dumps({"findings": []})
        mock_response = MagicMock(choices=[mock_choice], usage=MagicMock(prompt_tokens=5, completion_tokens=5))
        mock_client.chat.completions.create.return_value = mock_response
        client_factory = lambda: mock_client

        for l_type in ["technical", "logical", "bib"]:
            compute_func = get_lector_compute_func(l_type, client_factory)
            result = compute_func(None, self.extract_data, self.prompt_data)
            self.assertEqual(result["lector_type"], l_type)

    def test_watchmen_task(self):
        lector_data = {
            "findings": [{"issue": "Maybe an error", "box_id": 1, "page": 1, "type": "technical"}],
            "lector_type": "technical"
        }
        watchmen_prompt_data = {"system_prompt": "You are a watchman."}

        mock_client = MagicMock()
        mock_choice = MagicMock()
        mock_choice.message.content = json.dumps({
            "findings": [{"finding_id": 0, "is_pedantic": True}]
        })
        mock_response = MagicMock(choices=[mock_choice], usage=MagicMock(prompt_tokens=20, completion_tokens=5))
        mock_client.chat.completions.create.return_value = mock_response
        client_factory = lambda: mock_client

        compute_func = get_watchmen_compute_func(client_factory)
        result = compute_func(None, lector_data, self.extract_data, watchmen_prompt_data)

        self.assertEqual(len(result["findings"]), 1)
        self.assertTrue(result["findings"][0]["is_pedantic"])
        self.assertEqual(result["usage"]["completion_tokens"], 5)

    @patch("visual_lector.tasks.synctex.resolve_synctex")
    @patch("visual_lector.tasks.synctex.resolve_original_source")
    def test_synctex_task(self, mock_resolve_orig, mock_resolve_sync):
        lector_data = {
            "findings": [{"issue": "Error", "box_id": 1, "page": 1}],
            "lector_type": "technical"
        }
        mock_resolve_sync.return_value = ("main.tex", 42)
        mock_resolve_orig.return_value = ("source.tex", 10)

        result = synctex_task(None, lector_data, self.extract_data)

        self.assertEqual(len(result["findings"]), 1)
        f = result["findings"][0]
        self.assertEqual(f["tex_file"], "main.tex")
        self.assertEqual(f["original_file"], "source.tex")
        self.assertEqual(f["original_line"], 10)

if __name__ == "__main__":
    unittest.main()
