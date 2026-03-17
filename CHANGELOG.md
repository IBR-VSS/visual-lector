# Changelog - Visual Lector Refactoring

## [1.2.0] - 2026-03-17

### Engine Enhancements
- **Optimized Scheduling Order:**
    - The engine now calculates the minimal distance from each task to a requested "leaf" (target) node.
    - Added priority-based scheduling that favors `REUSE` nodes first (to quickly unblock dependents) and then nodes with the smallest distance to a target.
    - This ensures that as many requested artifacts as possible are finished in the shortest amount of time.
- **Execution Throttling:**
    - Refined `_execute_graph` to strictly respect the `max_workers` limit when submitting tasks to the thread pool, preventing over-subscription and ensuring the priority-based scheduling is honored.

### CLI Enhancements
- **Configurable Parallelism:**
    - Added `-j` / `--workers` command-line argument to allow users to configure the number of worker threads (defaulting to 10).
    - This replaces the previously hardcoded single-worker limit in `analyze_pages`.

### Bug Fixes
- **Test Suite Stability:**
    - Fixed `tests/test_engine.py` to match the current `Task` compute function signature (which now receives the `Node` object as the first argument).
    - Added `test_engine_scheduling_order` to verify the new priority-based task dispatcher.

### Architectural Changes: Graph-Based Execution Engine
The engine has been significantly overhauled to separate graph discovery from execution, enabling much better parallelism and observability.

- **Explicit Dependency Graph:**
    - The engine now explicitly discovers and constructs a Directed Acyclic Graph (DAG) of all required tasks before execution.
    - Added **Topological Fingerprinting**: Fingerprints are now calculated for the entire graph upfront, allowing the engine to identify all "dirty" nodes before starting any work.
    - Added **Graph Visualization**: The engine now dumps a `dependency_graph.dot` file visualizing the build plan, marking nodes as `REUSE` (green) or `REBUILD` (orange).
- **Improved Concurrency:**
    - Transitioned to a **Dispatcher-Worker** model. The main thread dispatches ready tasks (those with all dependencies satisfied) to a `ThreadPoolExecutor`.
    - Eliminated nested recursion in thread pools, which was causing subtle serialization and potential deadlocks.
    - The new scheduler uses a condition-variable based loop to maximize resource utilization while strictly respecting the `max_workers` limit for task execution.

- **Decomposed Pipeline (`src/visual_lector/tasks/`):**
    - The monolithic `analyze_pages` function in `cli.py` has been split into discrete, testable tasks:
        - `extract.py`: Handles PDF image and text box extraction.
        - `lector.py`: Manages LLM review cycles (Technical, Logical, Bib).
        - `watchmen.py`: Implements the review/filtering logic.
        - `synctex.py`: Handles SyncTeX and original source mapping.
    - Each task is an idempotent "JSON-to-JSON" transformation.

### Viewer Improvements
The interactive viewer was refactored to be more robust against various data formats (legacy vs. artifact-based) and to correctly handle the new task engine's output.

- **Robust Finding Assembly:**
    - `assemble_findings` now handles both wrapped (ArtifactStore) and unwrapped (Legacy) JSON formats.
    - Added compatibility for both `results` and `findings` keys in page JSONs.
    - Improved enrichment of findings with text box coordinates on-the-fly.
- **Improved Update Logic:**
    - `update_finding_in_data` now correctly updates the `done` status regardless of the internal JSON structure or wrapping.
- **New Tests:**
    - Added `tests/test_viewer.py` to verify finding assembly and update logic.
    - Added `tests/test_engine.py` to verify the DAG and caching mechanics.
    - Added `tests/test_tasks.py` to verify AI and SyncTeX logic with mocks.

### CLI Enhancements
- **Summary Reports:** Now outputs total findings, token usage, and estimated costs after each run.
- **Custom Lectors:** Added `--lector PROMPTFILE` argument to allow users to specify custom AI review prompts.
- **Mocking Support:** Added `MOCK_OPENAI=1` environment variable support to allow end-to-end pipeline testing without incurring OpenAI API costs.
- **Thin Wrapper:** `cli.py` now primarily focuses on argument parsing and DAG assembly.

### Design Decisions
- **Stable Dict Hashing:** Chose to sort keys during dictionary hashing to ensure that JSON re-serialization doesn't trigger false-positive rebuilds.
- **Legacy Compatibility:** Maintained a "legacy" export in `cli.py` that writes unwrapped JSONs for older viewers, while the viewer itself was upgraded to read both formats.
- **Source Code Hashing:** Decided to include the task's function source code in its fingerprint. This ensures that if you change the logic (e.g., adding a new field to findings), the engine automatically reruns the relevant steps.
- **Preservation of Extra Fields:** Updated `lector.py` to preserve all fields returned by the LLM (like `anchor`), ensuring future-proofing for UI features.
