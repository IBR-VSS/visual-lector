# Visual Lector

Visual Lector is an AI-powered tool to analyze and proofread PDF documents. It uses advanced Vision-Language Models to "read" your PDF, identifying logical, technical, and typographic issues with pixel-perfect precision.

![Visual Lector Screenshot](screenshot.png)

Almost all code in this repository was built using gemini-cli.

## Core Components

1.  **Analyzer (`visual-lector`)**: A high-performance, graph-based execution engine that orchestrates PDF extraction, AI analysis, and SyncTeX mapping.
2.  **Interactive Viewer (`visual-lector-viewer`)**: A web-based interface to review findings directly on the PDF, with deep integration into LaTeX workflows.

## Features

-   **Vision-AI Analysis**: Leverages GPT-4o/GPT-5 models to "see" layout issues that text-only tools miss.
-   **Graph-Based Engine**: Uses a Directed Acyclic Graph (DAG) for task orchestration, ensuring minimal re-computation through semantic fingerprinting.
-   **Configurable Parallelism**: Scale your analysis across multiple worker threads to process large documents quickly.
-   **SyncTeX Integration**: Bidirectional mapping between PDF findings and LaTeX source code. Click a finding to jump to the exact line in your editor.
-   **Watchmen Review**: An optional "second opinion" AI pass to filter out pedantic or hallucinated findings.

## Installation

Ensure you have Python 3.10 or newer and `synctex` (usually part of TeX Live) installed.

```bash
git clone <repository_url>
cd visual-lector
pip install -e .
```

## Setup

The tool retrieves your OpenAI API key from `~/.netrc`:

```text
machine api.openai.com
  login <your_email>
  password <your_openai_api_key>
```

## Usage

### 1. Analyze a PDF

Run the analyzer on a range of pages:

```bash
visual-lector document.pdf 1-10 --technical --logical -j 12
```

**Key Options:**
-   `1-10`: Page range (e.g., `1-3`, `5`, or `1-end`).
-   `--technical` / `--logical`: Choose which AI "lectors" to run.
-   `-j`, `--workers`: Number of parallel worker threads (default: 10).
-   `--watchmen`: Enable an additional AI review pass for higher precision.
-   `--force`: Re-run analysis even if fingerprints match.

The engine generates a `document.pdf_data/` directory and a `dependency_graph.dot` for inspection.

### 2. Interactive Review

Start the local review server:

```bash
visual-lector-viewer document.pdf
```

Visit `http://localhost:5001` to:
-   Visualize highlights directly on the PDF.
-   Sync findings to your editor (requires `emacsclient` or similar configured).
-   Mark findings as "resolved" (persisted to the JSON data).

## Development

Run the comprehensive test suite:
```bash
PYTHONPATH=src python3 -m unittest discover tests
```

## License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.
