#!/usr/bin/python3

import argparse
import base64
import io
import netrc
import json
import os
import logging
import fitz

from openai import OpenAI

from visual_lector.engine import ArtifactStore, Engine, Task, get_content_hash
from visual_lector.tasks import extract_page, get_lector_compute_func, get_watchmen_compute_func, synctex_task

def get_api_key():
    """Retrieves the OpenAI API key from .netrc."""
    try:
        n = netrc.netrc()
        _, _, api_key = n.authenticators("api.openai.com")
        return api_key
    except (FileNotFoundError, TypeError):
        raise RuntimeError("Credentials for api.openai.com not found in .netrc")

_client = None
def get_client():
    global _client
    if _client is None:
        if os.environ.get("MOCK_OPENAI"):
            class DummyMock:
                class Chat:
                    class Completions:
                        def create(self, **kwargs):
                            import time
                            time.sleep(1) # Simulate some work
                            class Msg:
                                content = '{"findings": [{"issue": "Mock issue", "box_id": 1, "page": 1, "finding_id": 0, "is_pedantic": true}]}'
                            class Choice:
                                message = Msg()
                            class Resp:
                                choices = [Choice()]
                                usage = type("Usage", (), {"prompt_tokens": 10, "completion_tokens": 10})()
                            return Resp()
                    def __init__(self):
                        self.completions = self.Completions()
                def __init__(self):
                    self.chat = self.Chat()
            _client = DummyMock()
        else:
            _client = OpenAI(api_key=get_api_key())
    return _client

# Model costs per 1M tokens (Input, Output)
MODEL_COSTS = {
    "gpt-5-mini": (0.15, 0.60), # Updated assumed rates
}

def calculate_cost(model, input_tokens, output_tokens):
    if model in MODEL_COSTS:
        input_cost, output_cost = MODEL_COSTS[model]
        return (input_tokens / 1_000_000 * input_cost) + (output_tokens / 1_000_000 * output_cost)
    return 0.0

def load_prompts(custom_lector_paths=None):
    prompts_content = {}
    prompt_dir = os.path.join(os.path.dirname(__file__), "prompts")
    for fn in os.listdir(prompt_dir):
        if not fn.endswith(".md"):
            continue
        with open(os.path.join(prompt_dir, fn)) as fd:
            prompts_content[fn[:-len(".md")]] = fd.read()
    
    if custom_lector_paths:
        for path in custom_lector_paths:
            name = os.path.splitext(os.path.basename(path))[0]
            with open(path, "r") as fd:
                prompts_content[name] = fd.read()
    return prompts_content

def analyze_pages(pdf_path, page_range, chunk_size, dpi, lectors, watchmen_enabled=False, force=False, max_tokens=4000, custom_lector_paths=None, max_workers=10):
    pdf_name = os.path.basename(pdf_path)
    data_dir = f"{pdf_path}_data"
    
    store = ArtifactStore(data_dir)
    with Engine(store, max_workers=max_workers) as engine:
        if "-" in page_range:
            start, end = map(int, page_range.split("-"))
        else:
            start = end = int(page_range)

        doc = fitz.open(pdf_path)
        pdf_mtime = os.path.getmtime(pdf_path)
        
        prompts = load_prompts(custom_lector_paths)
        pages_to_process_indices = list(range(start - 1, end))

        # Helper function to dynamically define consolidation tasks per page
        def make_consolidation_task(p_num):
            def consolidate(node, **kwargs):
                artifacts = store.load_all(f"page_{p_num}_")
                node.fingerprint = get_content_hash(artifacts)
                out = {'findings': [] }
                finding_map = {}
                box_map = {}
                for target, result in artifacts.items():
                    data = result['data']
                    if target == "extract":
                        out['boxes'] = data['boxes']
                        for box in data['boxes']:
                            box_map[box['box_id']] = box
                        out['pdf_path'] = data['pdf_path']
                        out['page_num'] = data['page_num']
                
                for target, result in artifacts.items():
                    data = result['data']
                    if target.startswith("lector_"):
                        lector = target[len("lector_"):]
                        for idx, f in enumerate(data['findings']):
                            f = dict(f)
                            f['finding_id'] = f"{lector}.{idx}"
                            out['findings'].append(f)
                            box = box_map[f['box_id']]
                            f['bbox'] = box['bbox']
                            f['sync_point'] = box['sync_point']
                            finding_map[f['finding_id']] = f

                for target, result in artifacts.items():
                    data = result['data']
                    if target.startswith("watchmen_"):
                        lector = target[len("watchmen_"):]
                        for idx, f in enumerate(data['findings']):
                            finding_id = f"{lector}.{idx}"
                            finding_map[finding_id]['is_pedantic'] = f['is_pedantic']
                
                    if target.startswith("synctex_"):
                        lector = target[len("synctex_"):]
                        for idx, f in enumerate(data['findings']):
                            finding_id = f"{lector}.{idx}"
                            finding_map[finding_id]['tex_file'] = f['tex_file']
                            finding_map[finding_id]['tex_line'] = f['tex_line'
]

                return out
            return consolidate

        all_page_targets = []
        total_usage = {"prompt_tokens": 0, "completion_tokens": 0}
        total_findings_count = 0

        for p_idx in pages_to_process_indices:
            p_num = p_idx + 1
            
            meta_name = f"page_{p_num}/metadata"
            meta_data = {
                "pdf_path": os.path.abspath(pdf_path),
                "page_idx": p_idx,
                "page_num": p_num,
                "dpi": dpi,
                "pdf_mtime": pdf_mtime
            }
            # Push static metadata
            store.save(meta_name, meta_data, get_content_hash(meta_data))
            
            extract_name = f"page_{p_num}/extract"
            engine.register(Task(extract_name, extract_page, {"metadata": meta_name}))
            
            consolidation_deps = {"extract": extract_name}
            
            for lector in lectors:
                prompt_name = f"prompt/{lector}"
                prompt_data = {
                    "system_prompt": prompts.get(lector, ""),
                    "output_format_prompt": prompts.get("output-format", "")
                }
                store.save(prompt_name, prompt_data, get_content_hash(prompt_data))
                
                lector_name = f"page_{p_num}/lector_{lector}"
                engine.register(Task(lector_name, get_lector_compute_func(lector, get_client, max_tokens=max_tokens), {
                    "extract_data": extract_name,
                    "prompt_data": prompt_name
                }))

                if watchmen_enabled:
                    w_prompt_name = "prompt/watchmen"
                    w_prompt_data = {"system_prompt": prompts.get("watchmen", "")}
                    store.save(w_prompt_name, w_prompt_data, get_content_hash(w_prompt_data))

                    w_name = f"page_{p_num}/watchmen_{lector}"
                    engine.register(Task(w_name, get_watchmen_compute_func(get_client, max_tokens=max_tokens), {
                        "lector_data": lector_name,
                        "extract_data": extract_name,
                        "watchmen_prompt_data": w_prompt_name
                    }))
                    consolidation_deps[f'watchmen_{lector}'] = w_name

                synctex_name = f"page_{p_num}/synctex_{lector}"
                engine.register(Task(synctex_name, synctex_task, {
                    "lector_data": lector_name,
                    "extract_data": extract_name
                }))
                consolidation_deps[f"synctex_{lector}"] = synctex_name
                
            final_page_target = f"page_{p_num}"
            engine.register(Task(final_page_target, make_consolidation_task(p_num), consolidation_deps))
            all_page_targets.append(final_page_target)

        if all_page_targets:
            logging.info(f"Building {len(all_page_targets)} pages in parallel...")
            engine.build_all(all_page_targets, force=force)

        for target in all_page_targets:
            res = engine.build(target)
            
            # Accumulate usage and findings from the underlying artifacts
            p_num = target.split("_")[1]
            for lector in lectors:
                # We check both lector and watchmen for tokens and findings
                for suffix in [f"lector_{lector}", f"watchmen_{lector}"]:
                    art_name = f"page_{p_num}/{suffix}"
                    art_wrapper = store.load(art_name)
                    if art_wrapper and "data" in art_wrapper:
                        data = art_wrapper["data"]
                        if "usage" in data:
                            total_usage["prompt_tokens"] += data["usage"]["prompt_tokens"]
                            total_usage["completion_tokens"] += data["usage"]["completion_tokens"]
                        
                        # Count findings: 
                        # If watchmen is enabled, we count results from the watchmen task.
                        # Otherwise, we count from the lector task.
                        if watchmen_enabled and suffix.startswith("watchmen_"):
                            total_findings_count += len(data.get("findings", []))
                        elif not watchmen_enabled and suffix.startswith("lector_"):
                            total_findings_count += len(data.get("findings", []))

    cost = calculate_cost("gpt-5-mini", total_usage["prompt_tokens"], total_usage["completion_tokens"])
    print(f"\n--- Summary ---")
    print(f"Total Findings: {total_findings_count}")
    print(f"Total Tokens:   {total_usage['prompt_tokens'] + total_usage['completion_tokens']} ({total_usage['prompt_tokens']} in, {total_usage['completion_tokens']} out)")
    print(f"Estimated Cost: ${cost:.4f}")
    print(f"---------------\n")

def main():
    parser = argparse.ArgumentParser(description="PDF Lector Tool")
    parser.add_argument("pdf", help="Path to the PDF file")
    parser.add_argument("range", help="Page range (e.g., 1-3 or 5)")
    parser.add_argument("--chunk-size", type=int, default=1, help="Number of pages per request (Currently unused in new pipeline)")
    parser.add_argument("--dpi", type=int, default=200, help="DPI for images")
    parser.add_argument("--max-tokens", type=int, default=4000, help="Max completion tokens")
    parser.add_argument("--technical", action="store_true", help="Run technical lector")
    parser.add_argument("--logical", action="store_true", help="Run logical lector")
    parser.add_argument("--lector", action="append", help="Path to a custom lector prompt file")
    parser.add_argument("--watchmen", action="store_true", help="Run watchmen review")
    parser.add_argument("--force", action="store_true", help="Force re-analysis of pages")
    parser.add_argument("-j", "--workers", type=int, default=10, help="Number of worker threads")
    parser.add_argument("-v", "--verbose", action="store_true", help="Enable verbose/debug logging")

    args = parser.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format='%(message)s')
    
    lectors = [l for l in ["technical", "logical"] if getattr(args, l)]
    if args.lector:
        for path in args.lector:
            name = os.path.splitext(os.path.basename(path))[0]
            if name not in lectors:
                lectors.append(name)

    analyze_pages(args.pdf, args.range, args.chunk_size, args.dpi, lectors, 
                  watchmen_enabled=args.watchmen, force=args.force, 
                  max_tokens=args.max_tokens, custom_lector_paths=args.lector,
                  max_workers=args.workers)

if __name__ == "__main__":
    main()
