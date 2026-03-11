# Changelog - Visual Lector Refactoring

## [1.1.0] - 2026-03-11

### Architectural Changes: Dependency-Driven Task Engine
The core of the application has been refactored from a procedural script into a reactive, dependency-driven task engine. This change significantly improves performance by avoiding redundant AI model calls and local computations.

- **New Core Engine (`src/visual_lector/engine.py`):**
    - Implemented `ArtifactStore` for persistent, JSON-fragment-based storage in the `.pdf_data` directory.
    - Implemented `Engine` and `Task` classes to manage a Directed Acyclic Graph (DAG) of processing steps.
    - Added **Semantic Fingerprinting**: Each processing step (Artifact) now stores a hash of its input data and the source code of the function that produced it. Rebuilds are only triggered if the fingerprint mismatches.
    - Added `get_content_hash` for stable hashing of complex nested dictionaries and lists.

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

### CLI Enhancements
- **Mocking Support:** Added `MOCK_OPENAI=1` environment variable support to allow end-to-end pipeline testing without incurring OpenAI API costs.
- **Thin Wrapper:** `cli.py` now primarily focuses on argument parsing and DAG assembly.

### Design Decisions
- **Stable Dict Hashing:** Chose to sort keys during dictionary hashing to ensure that JSON re-serialization doesn't trigger false-positive rebuilds.
- **Legacy Compatibility:** Maintained a "legacy" export in `cli.py` that writes unwrapped JSONs for older viewers, while the viewer itself was upgraded to read both formats.
- **Source Code Hashing:** Decided to include the task's function source code in its fingerprint. This ensures that if you change the logic (e.g., adding a new field to findings), the engine automatically reruns the relevant steps.
- **Preservation of Extra Fields:** Updated `lector.py` to preserve all fields returned by the LLM (like `anchor`), ensuring future-proofing for UI features.
