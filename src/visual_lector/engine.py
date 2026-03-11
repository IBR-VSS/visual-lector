import hashlib
import json
import os
import inspect
import logging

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

    def _get_path(self, artifact_name):
        safe_name = artifact_name.replace("/", "_")
        return os.path.join(self.base_dir, f"{safe_name}.json")

    def load(self, artifact_name):
        path = self._get_path(artifact_name)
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
    def __init__(self, store: ArtifactStore):
        self.store = store
        self.tasks = {}

    def register(self, task: Task):
        self.tasks[task.name] = task

    def build(self, artifact_name, force=False):
        if artifact_name not in self.tasks:
            # If it's an external artifact already in store, we just check if it exists
            cached = self.store.load(artifact_name)
            if cached is not None:
                return cached["data"]
            raise ValueError(f"No task registered to build artifact: {artifact_name}")
        
        task = self.tasks[artifact_name]
        
        input_kwargs = {}
        dep_fingerprints = {}
        
        # Build dependencies first
        for kwarg, dep_name in sorted(task.dependencies.items()):
            self.build(dep_name, force=force)
            cached_dep = self.store.load(dep_name)
            if cached_dep is None:
                 raise RuntimeError(f"Dependency failed to build or is missing: {dep_name}")
            input_kwargs[kwarg] = cached_dep["data"]
            dep_fingerprints[kwarg] = cached_dep["fingerprint"]
            
        code_hash = task.get_code_hash()
        current_fingerprint = get_content_hash(code_hash, dep_fingerprints)
        
        cached_fingerprint = self.store.get_fingerprint(artifact_name)
        
        if not force and cached_fingerprint == current_fingerprint:
            logging.info(f"Reusing artifact:    {artifact_name}")
            return self.store.load(artifact_name)["data"]
            
        logging.info(f"Rebuilding artifact: {artifact_name}")
        
        result = task.compute_func(**input_kwargs)
        self.store.save(artifact_name, result, current_fingerprint)
        
        return result
