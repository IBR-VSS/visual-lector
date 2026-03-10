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
import logging
import hashlib
from openai import OpenAI
from . import textbox
import fitz
from collections import defaultdict

def get_content_hash(*inputs):
    """Calculates a stable SHA256 hash of the given inputs.
    Special case for dictionaries: sorts keys and hashes (key, value) pairs.
    """
    hasher = hashlib.sha256()
    
    def update_hasher(item):
        if isinstance(item, dict):
            # Sort keys for stable dictionary hashing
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
        else:
            hasher.update(str(item).encode('utf-8'))

    for item in inputs:
        update_hasher(item)
    return hasher.hexdigest()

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
    logging.debug(cmd)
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
        logging.error(f"Error resolving original source: {e}")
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
                logging.debug(f"  Job completed. Tokens: {usage.prompt_tokens} in, {usage.completion_tokens} out. Cost: ${cost:.4f}")
                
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
        self.data = defaultdict(lambda: defaultdict(dict)) # page -> type -> data

    def get_lector_callback(self, lector_type, page_boxes_map):
        return lambda content: self._process_lector_output(lector_type, page_boxes_map, content)

    def _process_lector_output(self, lector_type, page_boxes_map, result_content):
        try:
            data = json.loads(result_content)
            # Group findings by page from the LLM output
            findings_by_p = defaultdict(list)
            for finding in data.get("findings", []):
                p_num = finding.get("page")
                if p_num is None:
                    logging.warning(f"{lector_type}: Finding missing page number.")
                    continue
                
                box_id = finding.get("box_id")
                boxes = page_boxes_map.get(p_num, [])
                
                # Reverted: find the box in our extracted list for SyncTeX info
                # box_id is expected as integer (e.g., 5)
                target_box = None
                if box_id is not None:
                    # In case LLM returns string instead of int
                    try:
                        box_idx = int(box_id)
                        if 1 <= box_idx <= len(boxes):
                            target_box = boxes[box_idx - 1]
                    except (ValueError, TypeError):
                        logging.warning(f"Invalid box_id '{box_id}' on page {p_num}")

                tex_file, tex_line, orig_file, orig_line = None, None, None, None
                if target_box:
                    x_pt, y_pt = map(int, target_box["sync_point"])
                    tex_file, tex_line = resolve_synctex(self.pdf_path, p_num, x_pt, y_pt)
                    orig_file, orig_line = resolve_original_source(tex_file, tex_line)

                # Keep only essential info in the stored finding
                stored_finding = {
                    "issue": finding.get("issue"),
                    "box_id": box_id,
                    "page": p_num,
                    "type": lector_type,
                    "tex_file": tex_file,
                    "tex_line": tex_line,
                    "original_file": orig_file,
                    "original_line": orig_line,
                    "done": False
                }
                
                findings_by_p[p_num].append(stored_finding)
                logging.info(f"{lector_type}: finding on page {p_num}")

            for p_num, findings in findings_by_p.items():
                self.data[p_num][lector_type]["results"] = findings

        except json.JSONDecodeError:
            logging.error(f"JSON Parsing failed for {lector_type}. Raw output: {result_content}")

    def get_watchmen_callback(self, lector_type, p_nums):
        return lambda content: self._process_watchmen_output(lector_type, p_nums, content)

    def _process_watchmen_output(self, lector_type, p_nums, result_content):
        try:
            watchmen_data = json.loads(result_content)
            findings_reports = watchmen_data.get("findings", [])
            
            # Map global finding_id back to page and local index
            global_w_list = []
            for p_num in p_nums:
                l_results = self.data[p_num].get(lector_type, {}).get("results", [])
                for idx, f in enumerate(l_results):
                    global_w_list.append((p_num, idx))
                
                # Clear old watchmen results for these pages
                w_key = "watchmen_" + lector_type
                self.data[p_num][w_key]["results"] = []
            
            for f_report in findings_reports:
                g_idx = f_report.get('finding_id')
                if g_idx is not None and 0 <= g_idx < len(global_w_list):
                    p_num, local_idx = global_w_list[g_idx]
                    findings = self.data[p_num].get(lector_type, {}).get("results", [])
                    if 0 <= local_idx < len(findings):
                        findings[local_idx]["is_pedantic"] = f_report['is_pedantic']
                    
                    # Store in watchmen key
                    w_key = "watchmen_" + lector_type
                    report_entry = f_report.copy()
                    report_entry["page"] = p_num 
                    self.data[p_num][w_key]["results"].append(report_entry)
                else:
                    logging.warning(f"Watchmen: Invalid global finding_id {g_idx} for {lector_type}")
        except json.JSONDecodeError:
            logging.error(f"Watchmen JSON Parsing failed for {lector_type}.")

def analyze_pages(pdf_path, page_range, chunk_size, dpi, max_tokens, lectors, watchmen_enabled=False, force=False):
    api_key = get_api_key()
    client = OpenAI(api_key=api_key)
    
    model_name = "gpt-5-mini"
    service = ModelService(client, model_name=model_name)

    pdf_name = os.path.basename(pdf_path)
    data_dir = f"{pdf_path}_data"
    os.makedirs(data_dir, exist_ok=True)

    if "-" in page_range:
        start, end = map(int, page_range.split("-"))
    else:
        start = end = int(page_range)

    doc = fitz.open(pdf_path)
    pdf_mtime = os.path.getmtime(pdf_path)
    page_width_pt = doc[0].rect.width if len(doc) > 0 else 300
    processor = FindingProcessor(pdf_path, page_width_pt)
    
    pages_to_process_indices = list(range(start - 1, end))

    # Pre-load existing data
    page_data_cache = {} # p_num -> full_json_content
    for p_idx in pages_to_process_indices:
        p_num = p_idx + 1
        page_file = os.path.join(data_dir, f"page_{p_num}.json")
        if os.path.exists(page_file):
            try:
                with open(page_file, "r") as f:
                    content = json.load(f)
                    page_data_cache[p_num] = content
                    # Populate processor with existing results to avoid overwriting them
                    # We check all possible lectors to preserve data from previous runs
                    for key in ["technical", "logical", "bib"]:
                        if key in content and content[key]:
                            processor.data[p_num][key] = content[key]
                        w_key = "watchmen_" + key
                        if w_key in content and content[w_key]:
                            processor.data[p_num][w_key] = content[w_key]
            except Exception as e:
                logging.error(f"Error loading {page_file}: {e}")
                page_data_cache[p_num] = {}
        else:
            page_data_cache[p_num] = {}

    # Load prompts
    prompts_content = {}
    prompt_dir = os.path.join(os.path.dirname(__file__), "prompts")
    for fn in os.listdir(prompt_dir):
        if not fn.endswith(".md"):
            continue
        with open(os.path.join(prompt_dir, fn)) as fd:
            prompts_content[fn[:-len(".md")]] = fd.read()

    # Step 1: Extract & Check Hashing for Lectors
    logging.info("Step 1: Checking for needed Lector jobs...")

    # We group by chunk to maintain efficiency for LLM calls
    for chunk_start in range(0, len(pages_to_process_indices), chunk_size):
        chunk_indices = pages_to_process_indices[chunk_start:chunk_start + chunk_size]
        
        # Determine if any lector needs to run for any page in this chunk
        needed_lectors_for_chunk = defaultdict(list) # lector_type -> list of p_num
        
        chunk_extract_data = {} # p_num -> {boxes, image_b64, hash}
        
        for p_idx in chunk_indices:
            p_num = p_idx + 1
            # Extract Hash: pdf mtime + page_num + dpi
            extract_hash = get_content_hash(pdf_mtime, p_num, dpi)
            cached_extract = page_data_cache[p_num].get("extract", {})
            
            # 1. Extract Step
            page_img_file = os.path.join(data_dir, f"page_{p_num}.jpg")
            
            if not force and cached_extract.get("hash") == extract_hash and "image_b64" in cached_extract:
                extract_result = cached_extract
            elif not force and cached_extract.get("hash") == extract_hash:
                # Hash matches but image is not in memory (normal case after saving)
                logging.info(f"Page {p_num}: Re-extracting image (not in memory)...")
                page_with_boxes, boxes = textbox.get_page_image_with_boxes(doc, p_idx, p_num, dpi=dpi)
                
                # Save the image for manual inspection if it doesn't exist
                if not os.path.exists(page_img_file):
                    page_with_boxes.save(page_img_file, "JPEG")

                extract_result = {
                    "hash": extract_hash,
                    "boxes": cached_extract.get("boxes", boxes),
                    "image_b64": encode_image(page_with_boxes),
                    "image_file": f"page_{p_num}.jpg"
                }
            else:
                logging.info(f"Page {p_num}: Extracting boxes and image...")
                page_with_boxes, boxes = textbox.get_page_image_with_boxes(doc, p_idx, p_num, dpi=dpi)
                
                # Save the image for manual inspection
                page_with_boxes.save(page_img_file, "JPEG")

                # Assign unique box_id (reverted to numerical per page)
                for i, box in enumerate(boxes):
                    box["box_id"] = i + 1

                extract_result = {
                    "hash": extract_hash,
                    "boxes": boxes,
                    "image_b64": encode_image(page_with_boxes),
                    "image_file": f"page_{p_num}.jpg"
                }
            
            # The image_b64 is needed for LLM but not for long-term storage
            # We will store it in a temporary variable for the LLM
            page_data_cache[p_num]["extract"] = extract_result
            chunk_extract_data[p_num] = extract_result

            # 2. Lector Step check
            for lector_type in lectors:
                prompt = prompts_content.get(lector_type, "")
                lector_input_hash = get_content_hash(extract_result["hash"], prompt, prompts_content.get("output-format", ""))
                
                cached_lector = page_data_cache[p_num].get(lector_type, {})
                if not force and cached_lector.get("hash") == lector_input_hash:
                    # Use cached findings (already loaded into processor.data)
                    pass
                else:
                    needed_lectors_for_chunk[lector_type].append(p_num)
                    # Reset data for this lector to clear old findings
                    processor.data[p_num][lector_type] = {"pending_hash": lector_input_hash}

        # Now queue jobs for this chunk if needed
        if needed_lectors_for_chunk:
            # Reconstruct user_content for LLM for the needed pages
            user_content = []
            page_boxes_map = {}
            for p_idx in chunk_indices:
                p_num = p_idx + 1
                ext = chunk_extract_data[p_num]
                page_boxes_map[p_num] = ext["boxes"]
                # Only send box_id and text to the AI
                boxes_text = "\n\n".join([f"Box {box['box_id']}: {box['text']}" for box in ext["boxes"]])
                user_content += [
                    {"type": "text", "text": f"This is page {p_num}.\nExtracted Text Boxes:\n{boxes_text}"},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{ext['image_b64']}", "detail": "high"}}
                ]

            for lector_type, p_nums in needed_lectors_for_chunk.items():
                logging.info(f"  Queueing {lector_type} for pages {p_nums}...")
                system_prompt = prompts_content[lector_type] + "\n\n" + prompts_content["output-format"]

                service.add_job(system_prompt, user_content, processor.get_lector_callback(lector_type, page_boxes_map),
                                reasoning_effort="medium",
                                max_tokens=len(p_nums) * 4000,
                                response_format={"type": "json_object"})

    if service.jobs:
        logging.info(f"Phase 1: Running Lector jobs ({len(service.jobs)} jobs)...")
        service.run()

    # After run, update hashes for the ones we just did
    for p_idx in pages_to_process_indices:
        p_num = p_idx + 1
        for lector_type in lectors:
            if "pending_hash" in processor.data[p_num][lector_type]:
                processor.data[p_num][lector_type]["hash"] = processor.data[p_num][lector_type].pop("pending_hash")

    # Step 2: Watchmen
    if watchmen_enabled:
        logging.info("Step 2: Checking for needed Watchmen jobs...")
        watchmen_prompt = prompts_content.get("watchmen", "")
        
        for chunk_start in range(0, len(pages_to_process_indices), chunk_size):
            chunk_indices = pages_to_process_indices[chunk_start:chunk_start + chunk_size]
            
            # Watchmen can run on any lector that has results
            all_possible_lectors = ["technical", "logical", "bib"]
            for lector_type in all_possible_lectors:
                needed_p_nums = []
                for p_idx in chunk_indices:
                    p_num = p_idx + 1
                    lector_data = processor.data[p_num].get(lector_type, {})
                    if not lector_data.get("results"): continue
                    
                    w_input_hash = get_content_hash(lector_data.get("hash"), watchmen_prompt)
                    cached_w = page_data_cache[p_num].get("watchmen_" + lector_type, {})
                    
                    if not force and cached_w.get("hash") == w_input_hash:
                        # Apply cached pedantic flags
                        w_results = cached_w.get("results", [])
                        l_results = lector_data.get("results", [])
                        # We need to map by finding_id because it's per page
                        # For simplicity, if page matches, apply
                        for w_rep in w_results:
                            if w_rep.get("page") == p_num:
                                idx = w_rep.get("finding_id")
                                if idx is not None and 0 <= idx < len(l_results):
                                    l_results[idx]["is_pedantic"] = w_rep.get("is_pedantic")
                        # Already loaded into processor.data during pre-load
                    else:
                        needed_p_nums.append(p_num)
                        # Reset watchmen data for this lector
                        processor.data[p_num]["watchmen_" + lector_type] = {"pending_hash": w_input_hash}

                if needed_p_nums:
                    # Run watchmen chunked
                    w_list = []
                    for p_num in needed_p_nums:
                        # Watchmen needs index-based finding list
                        l_results = processor.data[p_num][lector_type]["results"]
                        for idx, f in enumerate(l_results):
                            w_list.append({"page": p_num, "finding_id": idx, "issue": f["issue"]})
                    
                    if w_list:
                        logging.info(f"  Queueing watchmen for {lector_type} on pages {needed_p_nums}...")
                        
                        # We need to ensure we have the images for the needed pages
                        watchmen_user_content = []
                        for p_num in needed_p_nums:
                            # Re-check cache for image
                            ext = page_data_cache[p_num].get("extract", {})
                            page_img_file = os.path.join(data_dir, f"page_{p_num}.jpg")
                            
                            if "image_b64" not in ext:
                                logging.info(f"Page {p_num}: Re-extracting image for watchmen...")
                                # Find p_idx for p_num
                                p_idx = p_num - 1
                                page_with_boxes, _ = textbox.get_page_image_with_boxes(doc, p_idx, p_num, dpi=dpi)
                                ext["image_b64"] = encode_image(page_with_boxes)
                                
                                # Re-save the image if missing
                                if not os.path.exists(page_img_file):
                                    page_with_boxes.save(page_img_file, "JPEG")
                            boxes_text = "\n\n".join([f"Box {box['box_id']}: {box['text']}" for box in ext["boxes"]])
                            watchmen_user_content += [
                                {"type": "text", "text": f"This is page {p_num}.\nExtracted Text Boxes:\n{boxes_text}"},

                                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{ext['image_b64']}", "detail": "high"}}
                            ]

                        w_user_content = watchmen_user_content + [{"type": "text", "text": json.dumps(w_list)}]
                        service.add_job(watchmen_prompt, w_user_content, processor.get_watchmen_callback(lector_type, needed_p_nums),
                                        reasoning_effort="medium",
                                        response_format={"type": "json_object"})

        if service.jobs:
            logging.info(f"Phase 2: Running Watchmen jobs ({len(service.jobs)} jobs)...")
            service.run()
            for p_idx in pages_to_process_indices:
                p_num = p_idx + 1
                for lector_type in lectors:
                    key = "watchmen_" + lector_type
                    if "pending_hash" in processor.data[p_num][key]:
                        processor.data[p_num][key]["hash"] = processor.data[p_num][key].pop("pending_hash")

    # Step 3: Saving and Consolidation
    logging.info("Step 3: Saving results...")
    for p_idx in pages_to_process_indices:
        p_num = p_idx + 1
        
        # We don't want to store the image in the JSON
        extract_to_save = page_data_cache[p_num].get("extract", {}).copy()
        if "image_b64" in extract_to_save:
            del extract_to_save["image_b64"]

        p_out = {
            "extract": extract_to_save
        }
        for lector_type in ["technical", "logical", "bib"]:
            l_data = processor.data[p_num].get(lector_type, {})
            p_out[lector_type] = l_data
            
            w_key = "watchmen_" + lector_type
            p_out[w_key] = processor.data[p_num].get(w_key, {})

        page_file = os.path.join(data_dir, f"page_{p_num}.json")
        with open(page_file, "w") as f:
            json.dump(p_out, f, indent=2)

    stats = service.get_stats()
    logging.info(f"--- Summary ---\nModel: {stats['model']}\nTotal Input Tokens:  {stats['input_tokens']}\nTotal Output Tokens: {stats['output_tokens']}\nTotal Estimated Cost: ${stats['total_cost']:.4f}\n---------------")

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
    parser.add_argument("--force", action="store_true", help="Force re-analysis of pages")
    parser.add_argument("-v", "--verbose", action="store_true", help="Enable verbose/debug logging")

    args = parser.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format='%(message)s')
    
    lectors = [l for l in ["technical", "logical", "bib"] if getattr(args, l)]
    analyze_pages(args.pdf, args.range, args.chunk_size, args.dpi, args.max_tokens, lectors, watchmen_enabled=args.watchmen, force=args.force)

if __name__ == "__main__":
    main()
