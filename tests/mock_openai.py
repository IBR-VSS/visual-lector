import json
import os
import argparse
from unittest.mock import MagicMock

class MockOpenAI:
    def __init__(self, **kwargs):
        self.chat = MagicMock()
        self.chat.completions = MagicMock()
        
        def mock_create(*args, **kwargs):
            # Inspect system prompt to figure out what mock response to give
            messages = kwargs.get("messages", [])
            system_prompt = ""
            for m in messages:
                if m.get("role") == "system":
                    system_prompt = m.get("content", "")
                    
            if "watchmen" in system_prompt.lower():
                res = {"findings": [{"finding_id": 0, "is_pedantic": True}]}
            else:
                res = {
                    "findings": [
                        {
                            "issue": "Mock issue found",
                            "box_id": 1,
                            "page": 1
                        }
                    ]
                }
                
            mock_choice = MagicMock()
            mock_choice.message.content = json.dumps(res)
            mock_response = MagicMock()
            mock_response.choices = [mock_choice]
            return mock_response
            
        self.chat.completions.create.side_effect = mock_create
