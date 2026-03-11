import os
import json
import shutil
import tempfile
import unittest
from visual_lector.viewer import assemble_findings, update_finding_in_data

class TestViewer(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.temp_dir)

    def test_assemble_findings_new_format(self):
        # Data produced by new cli.py
        page_data = {
            "extract": {
                "boxes": [
                    {"box_id": 1, "bbox": [10, 10, 50, 20], "sync_point": [30, 15], "text": "Hello"}
                ]
            },
            "technical": {
                "findings": [
                    {"issue": "Typo", "box_id": 1, "page": 1, "type": "technical"}
                ],
                "lector_type": "technical"
            }
        }
        
        with open(os.path.join(self.temp_dir, "page_1.json"), "w") as f:
            json.dump(page_data, f)
            
        findings = assemble_findings(self.temp_dir)
        
        self.assertEqual(len(findings), 1)
        f = findings[0]
        self.assertEqual(f["issue"], "Typo")
        self.assertEqual(f["bbox"], [10, 10, 50, 20])
        self.assertEqual(f["sync_point"], [30, 15])

    def test_assemble_findings_legacy_format(self):
        # Old array format
        page_data = [
            {"issue": "Legacy", "box_id": 2, "page": 1, "bbox": [0,0,10,10]}
        ]
        with open(os.path.join(self.temp_dir, "page_1.json"), "w") as f:
            json.dump(page_data, f)
            
        findings = assemble_findings(self.temp_dir)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["issue"], "Legacy")

    def test_assemble_findings_results_key(self):
        # Some versions might use 'results' instead of 'findings'
        page_data = {
            "extract": {"boxes": []},
            "logical": {
                "results": [{"issue": "Logical error", "box_id": 1, "page": 2, "type": "logical"}]
            }
        }
        with open(os.path.join(self.temp_dir, "page_2.json"), "w") as f:
            json.dump(page_data, f)
            
        findings = assemble_findings(self.temp_dir)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["issue"], "Logical error")

    def test_assemble_findings_custom_lector(self):
        page_data = {
            "extract": {"boxes": []},
            "my_custom_lector": {
                "findings": [{"issue": "Custom issue", "box_id": 99, "page": 1, "type": "my_custom_lector"}]
            }
        }
        with open(os.path.join(self.temp_dir, "page_1.json"), "w") as f:
            json.dump(page_data, f)
            
        findings = assemble_findings(self.temp_dir)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["issue"], "Custom issue")
        self.assertEqual(findings[0]["type"], "my_custom_lector")

    def test_update_finding_new_format(self):
        page_data = {
            "technical": {
                "findings": [{"issue": "Test", "box_id": 1, "type": "technical", "done": False}]
            }
        }
        updated = update_finding_in_data(page_data, "Test", 1, "technical", True)
        self.assertTrue(updated)
        self.assertTrue(page_data["technical"]["findings"][0]["done"])

    def test_update_finding_wrapped(self):
        page_data = {
            "fingerprint": "abc",
            "data": {
                "technical": {
                    "findings": [{"issue": "Test", "box_id": 1, "type": "technical", "done": False}]
                }
            }
        }
        updated = update_finding_in_data(page_data, "Test", 1, "technical", True)
        self.assertTrue(updated)
        self.assertTrue(page_data["data"]["technical"]["findings"][0]["done"])

if __name__ == "__main__":
    unittest.main()
