import os
import shutil
import tempfile
import unittest
from visual_lector.engine import ArtifactStore, Task, Engine, get_content_hash

class TestEngine(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.store = ArtifactStore(self.temp_dir)

    def tearDown(self):
        shutil.rmtree(self.temp_dir)

    def test_get_content_hash(self):
        # Dicts should be hashed stably regardless of key order
        h1 = get_content_hash({"a": 1, "b": 2})
        h2 = get_content_hash({"b": 2, "a": 1})
        self.assertEqual(h1, h2)

        # Lists should be order dependent
        h3 = get_content_hash([1, 2])
        h4 = get_content_hash([2, 1])
        self.assertNotEqual(h3, h4)

    def test_engine_basic(self):
        engine = Engine(self.store)

        # Base artifact: just a static dict we push to the store directly
        self.store.save("base", {"value": 5}, get_content_hash("base"))

        # Task that adds 1
        def add_one(base_art):
            return {"value": base_art["value"] + 1}
        
        task1 = Task("plus_one", add_one, {"base_art": "base"})
        engine.register(task1)

        result = engine.build("plus_one")
        self.assertEqual(result, {"value": 6})

        self.store.save("base", {"value": 10}, get_content_hash("base2")) # Modify base
        result2 = engine.build("plus_one")
        self.assertEqual(result2, {"value": 11})

    def test_engine_rebuild_on_code_change(self):
        engine = Engine(self.store)
        self.store.save("base", {"value": 5}, get_content_hash("base"))

        self.call_count = 0
        
        def add_one(base_art):
            self.call_count += 1
            return {"value": base_art["value"] + 1}
            
        engine.register(Task("plus_one", add_one, {"base_art": "base"}))
        
        # First build
        res1 = engine.build("plus_one")
        self.assertEqual(self.call_count, 1)
        
        # Second build, should be cached
        res2 = engine.build("plus_one")
        self.assertEqual(self.call_count, 1)

        # Now let's change the function code slightly
        def add_one_v2(base_art):
            self.call_count += 1
            return {"value": base_art["value"] + 1} # changed comment
            
        engine.register(Task("plus_one", add_one_v2, {"base_art": "base"}))
        res3 = engine.build("plus_one")
        
        # It should rebuild because code hash changed
        self.assertEqual(self.call_count, 2)

if __name__ == "__main__":
    unittest.main()
