#!/usr/bin/python3

import argparse
import base64
import io
import netrc
import json
import subprocess
import re
import os
import concurrent.futures
from openai import OpenAI
from . import textbox
import fitz
from collections import defaultdict

def get_api_key():
    """Retrieves the OpenAI API key from .netrc."""
    try:
        n = netrc.netrc()
        _, _, api_key = n.authenticators("api.openai.com")
        return api_key
    except (FileNotFoundError, TypeError):
        raise RuntimeError("Credentials for api.openai.com not found in .netrc")

def get_last_line(filepath):
    try:
        with open(filepath, 'r') as f:
            return sum(1 for line in f)
    except:
        return -1

def run_synctex(pdf_path, page, x_pt, y_pt):
    cmd = ["synctex", "edit", "-o", f"{page}:{x_pt}:{y_pt}:{pdf_path}"]
    print(cmd)
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, check=True)
        stdout = result.stdout
        match = re.search(r"Input:(.*?)\nLine:(\d+)", stdout)
        if match:
            return match.group(1), int(match.group(2))
    except (FileNotFoundError, subprocess.CalledProcessError) as e:
        pass
    return None, None

def resolve_original_source(tex_file, tex_line):
    """Searches backwards from tex_line for a % LINE:path:line comment."""
    if not tex_file or tex_line is None:
        return None, None
    try:
        with open(tex_file, 'r') as f:
            lines = f.readlines()
            # tex_line is 1-indexed, so index is tex_line - 1
            # We search from the line itself or above
            for i in range(min(len(lines), tex_line) - 1, -1, -1):
                line = lines[i].strip()
                match = re.search(r"% LINE:(.*?):(\d+)", line)
                if match:
                    original_file = match.group(1)
                    original_line = int(match.group(2))
                    # Resolve relative path if necessary
                    if not os.path.isabs(original_file):
                        tex_dir = os.path.dirname(tex_file.replace("/build/", "/./"))
                        original_file = os.path.abspath(os.path.join(tex_dir, original_file))
                    return original_file, original_line
    except Exception as e:
        print(f"Error resolving original source: {e}")
    return None, None

def resolve_synctex(pdf_path, page, x_pt, y_pt):
    """Mappt PDF-Koordinaten via synctex auf LaTeX Source Lines with wobbling if hitting the last line."""
    wobble_offsets = [(0, 0), (0, -2), (0, 2), (-2, 0), (2, 0), (0, -5), (0, 5), (-5, 0), (5, 0)]
    
    for dx, dy in wobble_offsets:
        cur_x = x_pt + dx
        cur_y = y_pt + dy
        tex_file, tex_line = run_synctex(pdf_path, page, cur_x, cur_y)
        
        if tex_file and tex_line is not None:
            last_line = get_last_line(tex_file)
            if last_line != -1 and tex_line < last_line:
                return tex_file, tex_line
            if dx == wobble_offsets[-1][0] and dy == wobble_offsets[-1][1]:
                return tex_file, tex_line
    return None, None

def encode_image(image):
    """Converts a PIL image to a base64 encoded string."""
    buffered = io.BytesIO()
    image.save(buffered, format="JPEG")
    with open("/tmp/test.jpg", "w+") as fd:
        image.save(fd, format="JPEG")

    return base64.b64encode(buffered.getvalue()).decode('utf-8')

# Model costs per 1M tokens (Input, Output)
MODEL_COSTS = {
    "gpt-5-mini": (0.25, 2.0),
}

def calculate_cost(model, input_tokens, output_tokens):
    if model in MODEL_COSTS:
        input_cost, output_cost = MODEL_COSTS[model]
        return (input_tokens / 1_000_000 * input_cost) + (output_tokens / 1_000_000 * output_cost)
    return 0.0

class ModelService:
    def __init__(self, client, model_name="gpt-5-mini", max_workers=10):
        self.client = client
        self.model_name = model_name
        self.max_workers = max_workers
        self.jobs = []
        self.total_input_tokens = 0
        self.total_output_tokens = 0

    def add_job(self, system_prompt, user_content, callback, reasoning_effort="medium", response_format=None, max_tokens=None):
        self.jobs.append({
            "system_prompt": system_prompt,
            "user_content": user_content,
            "callback": callback,
            "reasoning_effort": reasoning_effort,
            "response_format": response_format,
            "max_tokens": max_tokens
        })

    def _execute_job(self, job):
        response = self.client.chat.completions.create(
            model=self.model_name,
            response_format=job["response_format"] or {"type": "text"},
            reasoning_effort=job["reasoning_effort"],
            max_completion_tokens=job["max_tokens"],
            messages=[
                {"role": "system", "content": job["system_prompt"]},
                {"role": "user", "content": job["user_content"]}
            ]
        )
        return response, job

    def run(self):
        if not self.jobs:
            return
        
        with concurrent.futures.ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            future_to_job = {executor.submit(self._execute_job, job): job for job in self.jobs}
            for future in concurrent.futures.as_completed(future_to_job):
                response, job = future.result()
                usage = response.usage
                self.total_input_tokens += usage.prompt_tokens
                self.total_output_tokens += usage.completion_tokens
                
                cost = calculate_cost(self.model_name, usage.prompt_tokens, usage.completion_tokens)
                print(f"  Job completed. Tokens: {usage.prompt_tokens} in, {usage.completion_tokens} out. Cost: ${cost:.4f}")
                
                job["callback"](response.choices[0].message.content)
        
        self.jobs = []

    def get_stats(self):
        total_cost = calculate_cost(self.model_name, self.total_input_tokens, self.total_output_tokens)
        return {
            "model": self.model_name,
            "input_tokens": self.total_input_tokens,
            "output_tokens": self.total_output_tokens,
            "total_cost": total_cost
        }

class FindingProcessor:
    def __init__(self, pdf_path, page_width_pt):
        self.pdf_path = pdf_path
        self.page_width_pt = page_width_pt
        self.findings = []

    def get_lector_callback(self, lector_type, page_boxes_map):
        return lambda content: self._process_lector_output(lector_type, page_boxes_map, content)

    def _process_lector_output(self, lector_type, page_boxes_map, result_content):
        count = 0
        try:
            data = json.loads(result_content)
            for finding in data.get("findings", []):
                p_num = finding.get("page")
                box_id = finding.get("box_id")
                finding["type"] = lector_type
                
                boxes = page_boxes_map.get(p_num, [])
                if box_id is not None and 1 <= box_id <= len(boxes):
                    box_data = boxes[box_id - 1]
                    finding["bbox"] = box_data["bbox"]
                    finding["sync_point"] = box_data["sync_point"]
                    x_pt, y_pt = map(int, box_data["sync_point"])
                else:
                    x_pt, y_pt = int(self.page_width_pt / 2), finding.get("y_pt", 0)
                    finding["bbox"], finding["sync_point"] = None, [x_pt, y_pt]

                finding["y_pt"] = y_pt
                tex_file, tex_line = resolve_synctex(self.pdf_path, p_num, x_pt, y_pt)
                finding["tex_file"], finding["tex_line"] = tex_file, tex_line
                finding["original_file"], finding["original_line"] = resolve_original_source(tex_file, tex_line)
                finding["done"] = False
                self.findings.append(finding)
                print(f"{lector_type}: finding on page {p_num}")

        except json.JSONDecodeError:
            print(f"JSON Parsing failed for {lector_type}. Raw output: {result_content}")

    def get_watchmen_callback(self, findings_subset):
        return lambda content: self._process_watchmen_output(findings_subset, content)

    def _process_watchmen_output(self, findings_subset, result_content):
        try:
            watchmen_data = json.loads(result_content)
            finding_map = dict(findings_subset)
            for f in watchmen_data.get("findings", []):
                ID = f.get('finding_id')
                if ID is None:
                    print("Weird report:", f)
                    continue
                finding_map[ID]["is_pedantic"] = f['is_pedantic']
        except json.JSONDecodeError:
            print("Watchmen JSON Parsing failed.")

def analyze_pages(pdf_path, page_range, chunk_size, dpi, max_tokens, lectors, watchmen_enabled=False):
    api_key = get_api_key()
    client = OpenAI(api_key=api_key)
    
    model_name = "gpt-5-mini"
    service = ModelService(client, model_name=model_name)

    pdf_name = os.path.basename(pdf_path)
    data_dir = f"{pdf_name}_data"
    os.makedirs(data_dir, exist_ok=True)

    if "-" in page_range:
        start, end = map(int, page_range.split("-"))
    else:
        start = end = int(page_range)

    doc = fitz.open(pdf_path)
    page_width_pt = doc[0].rect.width if len(doc) > 0 else 300
    processor = FindingProcessor(pdf_path, page_width_pt)
    
    pages_to_process = list(range(start - 1, end))

    with open(os.path.join(os.path.dirname(__file__), "prompts", "output-format.md")) as fd:
        output_format = fd.read()

    # Data structures to keep track of chunk context for watchmen
    chunks_context = []

    print(f"Preparation: Extracting images and boxes for {len(pages_to_process)} pages...")
    for chunk_start in range(0, len(pages_to_process), chunk_size):
        chunk_indices = pages_to_process[chunk_start:chunk_start + chunk_size]
        user_content = []
        page_boxes_map = {}
    
        for page_idx in chunk_indices:
            current_page_num = page_idx + 1
            page_with_boxes, boxes = textbox.get_page_image_with_boxes(doc, page_idx, dpi=dpi)
            page_boxes_map[current_page_num] = boxes
            base64_image = encode_image(page_with_boxes)
            
            boxes_text = "\n".join([f"Box {i+1}: {box['text']}" for i, box in enumerate(boxes)])
            user_content += [
                {"type": "text", "text": f"This is page {current_page_num}.\nExtracted Text Boxes:\n{boxes_text}"},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{base64_image}",
                                                    "detail": "high"
                                                    }}
            ]
        
        chunks_context.append({
            "page_nums": [idx + 1 for idx in chunk_indices],
            "user_content": user_content,
            "page_boxes_map": page_boxes_map
        })

        tokens = max_tokens if max_tokens is not None else len(chunk_indices) * 4000
        for lector_type in lectors:
            prompt_file = os.path.join(os.path.dirname(__file__), "prompts", f"{lector_type}-lector.md")
            if os.path.exists(prompt_file):
                with open(prompt_file) as fd:
                    system_prompt = fd.read() + "\n\n" + output_format
                print(f"  Queueing {lector_type} for pages {chunk_indices[0]+1}-{chunk_indices[-1]+1}...")
                service.add_job(system_prompt, user_content, processor.get_lector_callback(lector_type, page_boxes_map),
                                reasoning_effort="medium",
                                max_tokens=tokens,
                                response_format={"type": "json_object"})

    print(f"Phase 1: Running all Lector jobs ({len(service.jobs)} jobs)...")
    service.run()

    if watchmen_enabled and processor.findings:
        prompt_file = os.path.join(os.path.dirname(__file__), "prompts", "watchmen.md")
        if os.path.exists(prompt_file):
            with open(prompt_file) as fd:
                watchmen_prompt = fd.read()
            
            print(f"Phase 2: Running Watchmen review for all chunks...")
            for ctx in chunks_context:
                # Find findings belonging to pages in this chunk
                findings_subset = [(ID, f) for (ID, f) in enumerate(processor.findings)
                                           if f['page'] in ctx['page_nums']]
                if findings_subset:
                    w_list = [{'finding_id': ID,
                               'issue': f['issue']} for (ID, f) in findings_subset]
                    print(f"  Queueing watchmen for pages {ctx['page_nums']} ({len(w_list)} findings)...")

                    watchmen_user_content = ctx['user_content'] + [{"type": "text", "text": json.dumps(w_list)}]
                    service.add_job(watchmen_prompt, watchmen_user_content, processor.get_watchmen_callback(findings_subset),
                                    reasoning_effort="medium",
                                    response_format={"type": "json_object"})
            
            service.run()

    # Final Phase: Save all findings
    print("Phase 3: Saving results...")
    findings_by_page = defaultdict(list)
    for f in processor.findings:
        findings_by_page[f['page']].append(f)

    for p_num in pages_to_process:
        p_findings = findings_by_page.get(p_num, [])
        page_file = os.path.join(data_dir, f"page_{p_num}.json")
        with open(page_file, "w+") as f:
            json.dump(p_findings, f, indent=2)

    stats = service.get_stats()
    print(f"--- Summary ---\nModel: {stats['model']}\nTotal Input Tokens:  {stats['input_tokens']}\nTotal Output Tokens: {stats['output_tokens']}\nTotal Estimated Cost: ${stats['total_cost']:.4f}\n---------------")

def main():
    parser = argparse.ArgumentParser(description="PDF Lector Tool")
    parser.add_argument("pdf", help="Path to the PDF file")
    parser.add_argument("range", help="Page range (e.g., 1-3 or 5)")
    parser.add_argument("--chunk-size", type=int, default=1, help="Number of pages per request")
    parser.add_argument("--dpi", type=int, default=200, help="DPI for images")
    parser.add_argument("--max-tokens", type=int, default=None, help="Max completion tokens")
    parser.add_argument("--technical", action="store_true", help="Run technical lector")
    parser.add_argument("--logical", action="store_true", help="Run logical lector")
    parser.add_argument("--bib", action="store_true", help="Run bib lector")
    parser.add_argument("--watchmen", action="store_true", help="Run watchmen review")

    args = parser.parse_args()
    lectors = [l for l in ["technical", "logical", "bib"] if getattr(args, l)] or ["technical"]
    analyze_pages(args.pdf, args.range, args.chunk_size, args.dpi, args.max_tokens, lectors, watchmen_enabled=args.watchmen)

if __name__ == "__main__":
    main()
