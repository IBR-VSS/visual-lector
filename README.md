# Visual Lector

Visual Lector is an AI-powered tool to analyze and proofread PDF documents. It consists of two main parts:
1. An analyzer (`visual-lector`) that uses AI to identify issues in a PDF document and saves them as JSON.
2. An interactive web viewer (`visual-lector-viewer`) to visualize the findings directly on the PDF pages and mark them as resolved.

## Features

- **AI Analysis:** Uses large language models (via OpenAI API) to find logical and technical errors in PDFs.
- **SyncTeX Integration:** Maps findings back to your LaTeX source files automatically.
- **Interactive Review:** Review findings in your browser.
- **Watchmen Review:** An additional AI review step to filter out pedantic or incorrect findings.

## Installation

Ensure you have Python 3.8 or newer.

Clone the repository and install the package using pip:

```bash
git clone <repository_url>
cd visual-lector
pip install -e .
```

This will install the required dependencies (such as `openai`, `PyMuPDF`, and `Pillow`) and register the command-line tools.

## Setup

You need an OpenAI API key. The tool retrieves the key from your `~/.netrc` file. Add the following entry to `~/.netrc`:

```
machine api.openai.com
  login <your_email>
  password <your_openai_api_key>
```

Make sure the file permissions are correct (`chmod 600 ~/.netrc`).

## Usage

### 1. Analyze a PDF

Run the analyzer on your PDF file:

```bash
visual-lector path/to/document.pdf 1-5 --technical --logical
```

Options:
- `1-5`: The range of pages to analyze. You can also specify a single page like `5`.
- `--technical`: Run the technical lector (e.g. typography, layout).
- `--logical`: Run the logical lector (e.g. spelling, grammar, tone).
- `--watchmen`: Enable an additional review pass to filter out pedantic issues.
- `--chunk-size`: Number of pages to process per API request.
- `--dpi`: Rendering resolution (default: 150).

This step creates a `document.pdf_data` directory containing JSON files with the findings for each page.

### 2. View Findings

Start the interactive viewer:

```bash
visual-lector-viewer path/to/document.pdf
```

Open [http://localhost:5001](http://localhost:5001) in your browser. 
- You'll see the PDF with highlighted issues.
- Use the sidebar to inspect each issue.
- If SyncTeX is available, you can click on an issue to open your LaTeX editor at the exact source line.

## Development

To run the test suite, install pytest and run it:
```bash
pip install pytest
pytest
```
