import hashlib
import json
import os
import inspect
import logging
import threading
import concurrent.futures

def get_content_hash(*inputs):
    """Calculates a stable SHA256 hash of the given inputs."""
    hasher = hashlib.sha256()
    
    def update_hasher(item):
        if isinstance(item, dict):
            for k in sorted(item.keys()):
                update_hasher(k)
                update_hasher(item[k])
        elif isinstance(item, (list, tuple)):
            for i in item:
                update_hasher(i)
        elif isinstance(item, str):
            hasher.update(item.encode('utf-8'))
        elif isinstance(item, bytes):
            hasher.update(item)
        elif item is None:
            hasher.update(b'\x00')
        else:
            hasher.update(str(item).encode('utf-8'))

    for item in inputs:
        update_hasher(item)
    return hasher.hexdigest()

class ArtifactStore:
    def __init__(self, base_dir):
        self.base_dir = base_dir
        os.makedirs(self.base_dir, exist_ok=True)
        self._lock = threading.Lock()

    def _get_path(self, artifact_name):
        safe_name = artifact_name.replace("/", "_")
        return os.path.join(self.base_dir, f"{safe_name}.json")

    def load(self, artifact_name):
        path = self._get_path(artifact_name)
        with self._lock:
            if os.path.exists(path):
                try:
                    with open(path, "r") as f:
                        return json.load(f)
                except json.JSONDecodeError:
                    return None
        return None

    def save(self, artifact_name, data, fingerprint):
        path = self._get_path(artifact_name)
        wrapper = {
            "fingerprint": fingerprint,
            "data": data
        }
        with self._lock:
            with open(path, "w") as f:
                json.dump(wrapper, f, indent=2)

    def get_fingerprint(self, artifact_name):
        loaded = self.load(artifact_name)
        if loaded:
            return loaded.get("fingerprint")
        return None

class Task:
    def __init__(self, name, compute_func, dependencies=None):
        self.name = name
        self.compute_func = compute_func
        
        if isinstance(dependencies, list):
            self.dependencies = {dep: dep for dep in dependencies}
        elif isinstance(dependencies, dict):
            self.dependencies = dependencies
        else:
            self.dependencies = {}

    def get_code_hash(self):
        try:
            source = inspect.getsource(self.compute_func)
            
            # Capture closure variables to distinguish between factory-generated functions
            closure_vars = {}
            if self.compute_func.__closure__:
                for name, cell in zip(self.compute_func.__code__.co_freevars, self.compute_func.__closure__):
                    # We hash the representation of the cell contents
                    R = repr(cell.cell_contents)
                    # Skip Identifiers
                    if "at 0x" in R: continue
                    closure_vars[name] = R
            return get_content_hash(source, closure_vars)
        except (TypeError, OSError):
            # Fallback for builtins or if source is unavailable
            return get_content_hash(self.compute_func.__name__)

class Engine:
    def __init__(self, store: ArtifactStore, max_workers=10):
        self.store = store
        self.tasks = {}
        # We use a large pool for DAG traversal to avoid deadlocks (thread starvation),
        # but use a semaphore to limit actual task execution to the user-specified level.
        self.executor = concurrent.futures.ThreadPoolExecutor(max_workers=100)
        self.semaphore = threading.Semaphore(max_workers)
        self._results_cache = {} # name -> result_data
        self._in_progress = {}   # name -> Future
        self._lock = threading.RLock() # Re-entrant lock to prevent deadlocks in recursive calls

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.shutdown()

    def shutdown(self, wait=True):
        self.executor.shutdown(wait=wait)

    def register(self, task: Task):
        self.tasks[task.name] = task

    def build(self, artifact_name, force=False):
        """Builds a single artifact, potentially in parallel."""
        with self._lock:
            self._in_progress.clear()
            self._results_cache.clear()
        return self._build_node(artifact_name, self.executor, force)

    def build_all(self, artifact_names, force=False):
        """Builds multiple artifacts in parallel."""
        with self._lock:
            self._in_progress.clear()
            self._results_cache.clear()
        
        futures = {self.executor.submit(self._build_node, name, self.executor, force): name for name in artifact_names}
        return [f.result() for f in concurrent.futures.as_completed(futures)]

    def _build_node(self, artifact_name, executor, force):
        # 1. Check results cache first
        with self._lock:
            if not force and artifact_name in self._results_cache:
                return self._results_cache[artifact_name]
            
            # 2. Check if already in progress
            if artifact_name in self._in_progress:
                future = self._in_progress[artifact_name]
            else:
                future = None
        
        if future:
            return future.result()

        # 3. Start building
        new_future = concurrent.futures.Future()
        with self._lock:
            self._in_progress[artifact_name] = new_future

        try:
            result = self._execute_build(artifact_name, executor, force)
            with self._lock:
                self._results_cache[artifact_name] = result
            new_future.set_result(result)
            return result
        except Exception as e:
            logging.error(f"FAILED:     {artifact_name}: {e}")
            new_future.set_exception(e)
            raise

    def _execute_build(self, artifact_name, executor, force):
        if artifact_name not in self.tasks:
            # If it's an external artifact already in store, we just check if it exists
            cached = self.store.load(artifact_name)
            if cached is not None:
                return cached["data"]
            raise ValueError(f"No task registered to build artifact: {artifact_name}")
        
        task = self.tasks[artifact_name]
        
        # Resolve dependencies in parallel to maximize utilization
        dep_items = sorted(task.dependencies.items()) # (kwarg, dep_name)
        
        input_kwargs = {}
        dep_fingerprints = {}

        if dep_items:
            # Submit all dependencies to the executor to resolve them in parallel
            dep_futures = {executor.submit(self._build_node, dep_name, executor, force): kwarg 
                           for kwarg, dep_name in dep_items}
            
            for f in concurrent.futures.as_completed(dep_futures):
                kwarg = dep_futures[f]
                dep_name = task.dependencies[kwarg]
                data = f.result()
                
                # We need the fingerprint from the store after build
                cached_dep = self.store.load(dep_name)
                input_kwargs[kwarg] = data
                dep_fingerprints[kwarg] = cached_dep["fingerprint"]
        
        code_hash = task.get_code_hash()
        current_fingerprint = get_content_hash(code_hash, dep_fingerprints)
        
        cached_fingerprint = self.store.get_fingerprint(artifact_name)
        
        if not force and cached_fingerprint == current_fingerprint:
            logging.info(f"UP-TO-DATE: {artifact_name}")
            return self.store.load(artifact_name)["data"]
            
        logging.info(f"STARTING:   {artifact_name}")
        
        # Use semaphore to limit actual execution parallelism to user-specified level
        with self.semaphore:
            result = task.compute_func(**input_kwargs)
            
        self.store.save(artifact_name, result, current_fingerprint)
        logging.info(f"COMPLETED:  {artifact_name}")
        
        return result
