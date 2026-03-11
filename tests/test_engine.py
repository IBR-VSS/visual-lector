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

    def test_engine_parallel_no_deadlock(self):
        # We use a very small thread pool (1 worker)
        # and a task that has a dependency.
        # If the root task consumes the only thread and then waits for the dependency
        # to be scheduled on the pool, it would deadlock.
        # Our current implementation resolves dependencies in the same thread, so it should pass.
        with Engine(self.store, max_workers=1) as engine:
            self.store.save("leaf", {"v": 10}, "leaf_h")
            
            def mid_func(leaf):
                return {"v": leaf["v"] + 1}
            engine.register(Task("mid", mid_func, {"leaf": "leaf"}))
            
            def root_func(mid):
                return {"v": mid["v"] + 1}
            engine.register(Task("root", root_func, {"mid": "mid"}))
            
            # This should complete without hanging
            result = engine.build("root")
            self.assertEqual(result["v"], 12)

    def test_engine_build_all_parallelism(self):
        import time
        # Verify that build_all actually runs things in parallel
        with Engine(self.store, max_workers=5) as engine:
            def slow_task():
                time.sleep(0.2)
                return {"done": True}
            
            names = [f"task_{i}" for i in range(5)]
            for name in names:
                engine.register(Task(name, slow_task))
            
            start = time.time()
            engine.build_all(names)
            duration = time.time() - start
            
            # If sequential, it would take > 1.0s. 
            # If parallel, it should take ~0.2s (+ overhead).
            self.assertLess(duration, 0.5)

if __name__ == "__main__":
    unittest.main()
