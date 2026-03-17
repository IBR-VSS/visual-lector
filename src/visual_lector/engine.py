import hashlib
import json
import os
import inspect
import logging
import threading
import concurrent.futures
from collections import deque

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

    def load_all(self, prefix):
        """Loads all artifacts that have a certain prefix"""
        ret = {}
        for fn in os.listdir(self.base_dir):
            if fn.startswith(prefix) and fn.endswith(".json"):
                artifact = fn[:-len(".json")]
                ret[fn[len(prefix):-len(".json")]] = self.load(fn[:-len(".json")])
        return ret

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

class Node:
    def __init__(self, name, task=None):
        self.name = name
        self.task = task # None if it's an external artifact
        self.dependencies = {} # kwarg -> Node
        self.dependents = set()
        self.fingerprint = None
        self.state = "PENDING" # REUSE, REBUILD, PENDING
        self.data = None
        self.min_dist_to_leaf = float('inf')

class Engine:
    def __init__(self, store: ArtifactStore, max_workers=10):
        self.store = store
        self.tasks = {}
        self.max_workers = max_workers
        self.executor = concurrent.futures.ThreadPoolExecutor(max_workers=self.max_workers)
        self._lock = threading.RLock()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.shutdown()

    def shutdown(self, wait=True):
        self.executor.shutdown(wait=wait)

    def register(self, task: Task):
        self.tasks[task.name] = task

    def build(self, artifact_name, force=False):
        return self.build_all([artifact_name], force=force)[0]

    def build_all(self, artifact_names, force=False):
        # 1. Discovery & Graph Construction
        graph = self._discover_graph(artifact_names)
        
        # 2. Semantic Fingerprinting
        self._calculate_fingerprints(graph)
        
        # 3. Determine execution state
        self._determine_state(graph, force)
        
        # 4. Dump DOT
        self._dump_dot(graph, "dependency_graph.dot")
        
        # 5. Execute
        self._execute_graph(graph)
        
        return [graph[name].data for name in artifact_names]

    def _discover_graph(self, artifact_names):
        graph = {}
        queue = deque(artifact_names)
        while queue:
            name = queue.popleft()
            if name in graph: continue
            
            node = Node(name, self.tasks.get(name))
            graph[name] = node
            
            if node.task:
                for kwarg, dep_name in node.task.dependencies.items():
                    if dep_name not in graph:
                        queue.append(dep_name)
        
        # Wire up graph
        for node in graph.values():
            if node.task:
                for kwarg, dep_name in node.task.dependencies.items():
                    dep_node = graph[dep_name]
                    node.dependencies[kwarg] = dep_node
                    dep_node.dependents.add(node)

        # Calculate the minimal distance to a leaf node (one of the artifact_names)
        queue = deque()
        for name in artifact_names:
            node = graph[name]
            node.min_dist_to_leaf = 0
            queue.append(node)
        
        while queue:
            curr = queue.popleft()
            for dep_node in curr.dependencies.values():
                if dep_node.min_dist_to_leaf > curr.min_dist_to_leaf + 1:
                    dep_node.min_dist_to_leaf = curr.min_dist_to_leaf + 1
                    queue.append(dep_node)
        
        return graph

    def _calculate_fingerprints(self, graph):
        # Topologically calculate fingerprints
        # We find nodes without dependencies first
        in_degree = {name: len(node.dependencies) for name, node in graph.items()}
        queue = deque([name for name, d in in_degree.items() if d == 0])
        
        processed_count = 0
        while queue:
            name = queue.popleft()
            node = graph[name]
            processed_count += 1
            
            if node.task:
                code_hash = node.task.get_code_hash()
                dep_fingerprints = {kwarg: dep.fingerprint for kwarg, dep in node.dependencies.items()}
                node.fingerprint = get_content_hash(code_hash, dep_fingerprints)
            else:
                # External artifact, load fingerprint from store
                node.fingerprint = self.store.get_fingerprint(name)
                if node.fingerprint is None:
                    # If it's a static artifact just added to store without fingerprint, we hash its data
                    loaded = self.store.load(name)
                    if loaded:
                        node.fingerprint = loaded.get("fingerprint") or get_content_hash(loaded.get("data"))
            
            for dependent in node.dependents:
                in_degree[dependent.name] -= 1
                if in_degree[dependent.name] == 0:
                    queue.append(dependent.name)
        
        if processed_count < len(graph):
            raise RuntimeError("Cycle detected in dependency graph")

    def _determine_state(self, graph, force):
        for node in graph.values():
            if node.task is None:
                # Source artifact
                node.state = "REUSE"
                continue
                
            cached_fp = self.store.get_fingerprint(node.name)
            if not force and cached_fp == node.fingerprint:
                node.state = "REUSE"
            else:
                node.state = "REBUILD"

    def _dump_dot(self, graph, path):
        with open(path, "w") as f:
            f.write("digraph G {\n")
            f.write('  rankdir="LR";\n')
            f.write('  node [shape=box, style=filled];\n')
            for name, node in graph.items():
                color = "green" if node.state == "REUSE" else "orange"
                f.write(f'  "{name}" [fillcolor={color}];\n')
                for kwarg, dep in node.dependencies.items():
                    f.write(f'  "{dep.name}" -> "{name}" [label="{kwarg}"];\n')
            f.write("}\n")
        logging.info(f"Dependency graph dumped to {path}")

    def _execute_graph(self, graph):
        # Use a scheduler to dispatch tasks
        in_degree = {name: len(node.dependencies) for name, node in graph.items()}
        ready_queue = deque([name for name, d in in_degree.items() if d == 0])
        
        futures = {}
        
        lock = threading.Lock()
        condition = threading.Condition(lock)
        
        pending_count = len(graph)
        
        while pending_count > 0:
            with condition:
                # Dispatch ready tasks
                while ready_queue:
                    if len(ready_queue) > 1:
                        # Prioritize REUSE nodes first, then those with minimal distance to a leaf node.
                        ready_queue = deque(sorted(ready_queue, key=lambda n: (graph[n].state != "REUSE", graph[n].min_dist_to_leaf)))
                    
                    name = ready_queue[0]
                    node = graph[name]
                    
                    if node.state == "REUSE":
                        ready_queue.popleft()
                        logging.debug(f"UP-TO-DATE: {name}")
                        loaded = self.store.load(name)
                        if loaded is None:
                            raise RuntimeError(f"Artifact {name} marked as REUSE but missing from store")
                        node.data = loaded["data"]
                        self._mark_done(node, in_degree, ready_queue)
                        pending_count -= 1
                    elif len(futures) < self.max_workers:
                        ready_queue.popleft()
                        if node.task is None:
                             raise RuntimeError(f"Artifact {name} needs rebuild but has no task registered")
                        
                        # Prepare inputs
                        input_kwargs = {kwarg: dep.data for kwarg, dep in node.dependencies.items()}
                        future = self.executor.submit(self._run_task, node, input_kwargs)
                        futures[future] = name
                    else:
                        # No more worker capacity, wait for some task to finish
                        break
                
                if not futures and pending_count > 0 and not ready_queue:
                    # This should not happen if graph is valid
                    raise RuntimeError("Deadlock in execution scheduler")

            # Wait for any future to complete
            if futures:
                done, _ = concurrent.futures.wait(futures.keys(), return_when=concurrent.futures.FIRST_COMPLETED)
                for f in done:
                    name = futures.pop(f)
                    node = graph[name]
                    try:
                        node.data = f.result()
                        with condition:
                            self._mark_done(node, in_degree, ready_queue)
                            pending_count -= 1
                            condition.notify_all()
                    except Exception as e:
                        logging.error(f"FAILED:     {name}: {e}")
                        # Cleanup and abort
                        for pf in futures: pf.cancel()
                        raise

    def _mark_done(self, node, in_degree, ready_queue):
        for dependent in node.dependents:
            in_degree[dependent.name] -= 1
            if in_degree[dependent.name] == 0:
                ready_queue.append(dependent.name)

    def _run_task(self, node, input_kwargs):
        logging.info(f"STARTING:   {node.name} {node.task.compute_func}")
        result = node.task.compute_func(node, **input_kwargs)
        self.store.save(node.name, result, node.fingerprint)
        logging.info(f"COMPLETED:  {node.name}, {node.fingerprint}")
        return result
