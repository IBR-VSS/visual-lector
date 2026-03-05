#!/usr/bin/python3

import argparse
import base64
import io
import netrc
import json
import subprocess
import re
import os
from openai import OpenAI
import textbox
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
    # print(" ".join(cmd))
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, check=True)
        stdout = result.stdout
        match = re.search(r"Input:(.*?)\nLine:(\d+)", stdout)
        if match:
            return match.group(1), int(match.group(2))
    except (FileNotFoundError, subprocess.CalledProcessError) as e:
        print(e)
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
            # If we successfully read the file and it doesn't point to the very last line, accept it.
            if last_line != -1 and tex_line < last_line:
                return tex_file, tex_line
            # If it's the last try or we can't determine the last line, just return what we have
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
    "gpt-4o": (2.50, 10.00),
    "gpt-4o-mini": (0.15, 0.60),
    "o3-mini": (1.10, 4.40),
    "gpt-5-mini": (1.10, 4.40), # Assuming similar to o3-mini for now
}

def calculate_cost(model, input_tokens, output_tokens):
    if model in MODEL_COSTS:
        input_cost, output_cost = MODEL_COSTS[model]
        return (input_tokens / 1_000_000 * input_cost) + (output_tokens / 1_000_000 * output_cost)
    return 0.0

def analyze_pages(pdf_path, page_range, chunk_size, dpi, max_tokens, lectors, watchmen_enabled=False):
    api_key = get_api_key()
    client = OpenAI(api_key=api_key)
    
    pdf_name = os.path.basename(pdf_path)
    data_dir = f"{pdf_name}_data"
    os.makedirs(data_dir, exist_ok=True)

    # Parse range (e.g., "1-3" or "5")
    if "-" in page_range:
        start, end = map(int, page_range.split("-"))
    else:
        start = end = int(page_range)

    doc = fitz.open(pdf_path)
    page_width_pt = doc[0].rect.width if len(doc) > 0 else 300
    
    start_idx = start - 1
    end_idx = end - 1
    pages_to_process = list(range(start_idx, end_idx + 1))

    # Read output format
    with open("prompts/output-format.md") as fd:
        output_format = fd.read()

    total_input_tokens = 0
    total_output_tokens = 0
    model_name = "gpt-5-mini"

    # Process pages in chunks
    for chunk_start in range(0, len(pages_to_process), chunk_size):
        chunk_indices = pages_to_process[chunk_start:chunk_start + chunk_size]

        user_content = []
        page_boxes_map = {}
    
        for page_idx in chunk_indices:
            current_page_num = page_idx + 1
            
            # Use textbox module to get image and boxes
            page_with_boxes, boxes = textbox.get_page_image_with_boxes(doc, page_idx, dpi=dpi)
            page_boxes_map[current_page_num] = boxes
            
            base64_image = encode_image(page_with_boxes)
            user_content += [
                {"type": "text", "text": f"This is page {current_page_num}."},
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/jpeg;base64,{base64_image}",
                                  "detail": 'high'
                                  }
                },
            ]
        
        # Calculate tokens dynamically if not explicitly provided
        tokens = max_tokens if max_tokens is not None else len(chunk_indices) * 4000


        for lector_type in lectors:
            prompt_file = f"prompts/{lector_type}-lector.md"
            if not os.path.exists(prompt_file):
                print(f"Warning: Prompt file {prompt_file} not found. Skipping {lector_type}.")
                continue

            with open(prompt_file) as fd:
                system_prompt = fd.read() + "\n\n" + output_format 

            print(f"Running {lector_type} lector for pages {chunk_indices[0]+1}-{chunk_indices[-1]+1}...")
            response = client.chat.completions.create(
                model=model_name,
                response_format={ "type": "json_object" },
                # reasoning_effort="minimal",
                max_completion_tokens=tokens,
                messages=[
                    {
                        "role": "system",
                        "content": system_prompt,
                    },
                    {
                        "role": "user",
                        "content": user_content
                    }
                ]
            )

            usage = response.usage
            in_tokens = usage.prompt_tokens
            out_tokens = usage.completion_tokens
            total_input_tokens += in_tokens
            total_output_tokens += out_tokens
            
            cost = calculate_cost(model_name, in_tokens, out_tokens)
            print(f"  Tokens: {in_tokens} in, {out_tokens} out. Cost: ${cost:.4f}")

            result_content = response.choices[0].message.content
            try:
                data = json.loads(result_content)

                findings = []
                for finding in data.get("findings", []):
                    p_num = finding.get("page")
                    box_id = finding.get("box_id")
                    finding["type"] = lector_type
                    boxes = page_boxes_map.get(p_num, [])
                    if box_id is not None and 1 <= box_id <= len(boxes):
                        box_data = boxes[box_id - 1]
                        bbox = box_data["bbox"]
                        sync_point = box_data["sync_point"]
                        x_pt = int(sync_point[0])
                        y_pt = int(sync_point[1])
                        finding["bbox"] = bbox
                        finding["sync_point"] = sync_point
                    else:
                        x_pt = int(page_width_pt / 2)
                        y_pt = finding.get("y_pt", 0)
                        finding["bbox"] = None
                        finding["sync_point"] = [x_pt, y_pt]
                    
                    finding["y_pt"] = y_pt
                    
                    tex_file, tex_line = resolve_synctex(pdf_path, p_num, x_pt, y_pt)
                    
                    finding["tex_file"] = tex_file
                    finding["tex_line"] = tex_line
                    finding["done"] = False

                    findings.append(finding)

            except json.JSONDecodeError:
                print(f"JSON Parsing failed for {lector_type}. Raw output:")
                print(result_content)

        if watchmen_enabled and findings:
            prompt_file = "prompts/watchmen.md"
            if os.path.exists(prompt_file):
                with open(prompt_file) as fd:
                    watchmen_prompt = fd.read()

                    print(f"Running watchmen for {len(findings)} findings...")

                    w = [{'page': f['page'],
                          'box_id': f['box_id'],
                          'issue': f['issue']} for f in findings]

                    response = client.chat.completions.create(
                        model=model_name,
                        response_format={ "type": "json_object" },
                        messages=[
                            {"role": "system", "content": watchmen_prompt},
                            {"role": "user", "content": [
                                {"type": "text", "text": json.dumps(w)}
                            ]}
                        ]
                    )

                    usage = response.usage
                    in_tokens = usage.prompt_tokens
                    out_tokens = usage.completion_tokens
                    total_input_tokens += in_tokens
                    total_output_tokens += out_tokens
                    cost = calculate_cost(model_name, in_tokens, out_tokens)
                    print(f"  Watchmen Tokens: {in_tokens} in, {out_tokens} out. Cost: ${cost:.4f}")

                    try:
                        watchmen_data = json.loads(response.choices[0].message.content)
                        print(watchmen_data)
                        findings_map = {} # (page, box_id) -> is_pedantic
                        for f in findings:
                            key = (f.get("page"), f.get("box_id"))
                            findings_map[key] = f
                        print(findings_map)
                        for wf in watchmen_data["findings"]:
                            key = (wf.get("page"), wf.get("box_id"))
                            findings_map[key]['is_pedantic'] = wf.get("is_pedantic", False)

                    except json.JSONDecodeError:
                        print("Watchmen JSON Parsing failed.")

        # After processing all lectors for this chunk, save/override findings.
        findings_by_page = defaultdict(list)
        for f in findings:
            findings_by_page[f['page']].append(f)

        for p_num, p_findings in findings_by_page.items():
            page_file = os.path.join(data_dir, f"page_{p_num}.json")
            with open(page_file, "w+") as f:
                json.dump(p_findings, f, indent=2)

        print("\n")

    total_cost = calculate_cost(model_name, total_input_tokens, total_output_tokens)
    print("--- Summary ---")
    print(f"Model: {model_name}")
    print(f"Total Input Tokens:  {total_input_tokens}")
    print(f"Total Output Tokens: {total_output_tokens}")
    print(f"Total Estimated Cost: ${total_cost:.4f}")
    print("---------------")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="PDF Lector Tool with .netrc authentication")
    parser.add_argument("pdf", help="Path to the PDF file")
    parser.add_argument("range", help="Page range (e.g., 1-3 or 5)")
    parser.add_argument("--chunk-size", type=int, default=1, help="Number of pages to process per API request (default: 1)")
    parser.add_argument("--dpi", type=int, default=150, help="Resolution of the extracted images in DPI (default: 200)")
    parser.add_argument("--max-tokens", type=int, default=None, help="Maximum completion tokens per request (default: chunk_size * 4000)")
    parser.add_argument("--technical", action="store_true", help="Run technical lector")
    parser.add_argument("--logical", action="store_true", help="Run logical lector")
    parser.add_argument("--watchmen", action="store_true", help="Run second-layer watchmen review")

    args = parser.parse_args()
    
    lectors = []
    if args.technical:
        lectors.append("technical")
    if args.logical:
        lectors.append("logical")
    
    if not lectors:
        # Default behavior if none specified
        lectors = ["technical"]
        
    analyze_pages(args.pdf, args.range, args.chunk_size, args.dpi, args.max_tokens, lectors, watchmen_enabled=args.watchmen)

