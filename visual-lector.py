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

def analyze_pages(pdf_path, page_range, chunk_size, dpi, max_tokens):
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
                {"type": "text", "text": f"Review page {current_page_num}. Use the red numbers beside the red boxes for the 'box_id'."},
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/jpeg;base64,{base64_image}"}
                },
            ]
        
        # Calculate tokens dynamically if not explicitly provided
        tokens = max_tokens if max_tokens is not None else len(chunk_indices) * 1000

        with open("instruct.txt") as fd:
            system_prompt=fd.read()

        response = client.chat.completions.create(
            model="gpt-5-mini",
            response_format={ "type": "json_object" },
            reasoning_effort="minimal",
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

        result_content = response.choices[0].message.content
        try:
            data = json.loads(result_content)
            findings_by_page = {}
            
            for finding in data.get("findings", []):
                p_num = finding.get("page")
                box_id = finding.get("box_id")
                issue = finding.get("issue")
                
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
                
                finding["y_pt"] = y_pt # Add y_pt for backward compatibility or display
                
                tex_file, tex_line = resolve_synctex(pdf_path, p_num, x_pt, y_pt)
                
                finding["tex_file"] = tex_file
                finding["tex_line"] = tex_line
                finding["done"] = False

                if p_num not in findings_by_page:
                    findings_by_page[p_num] = []
                findings_by_page[p_num].append(finding)

            for p_num, findings in findings_by_page.items():
                page_file = os.path.join(data_dir, f"page_{p_num}.json")
                with open(page_file, "w+") as f:
                    json.dump(findings, f, indent=2)

                # for finding in findings:
                #     issue = finding.get("issue")
                #     box_id = finding.get("box_id")
                #     tex_file = finding.get("tex_file")
                #     tex_line = finding.get("tex_line")
                #     if tex_file and tex_line:
                #         print(f"- [{tex_file}:{tex_line}] (Seite {p_num}, Box {box_id}) {issue}")
                #     else:
                #         print(f"- [Seite {p_num}, Box {box_id}] {issue}")

        except json.JSONDecodeError:
            print("JSON Parsing fehlgeschlagen. Rohe Ausgabe:")
            print(result_content)

        print("\n")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="PDF Lector Tool with .netrc authentication")
    parser.add_argument("pdf", help="Path to the PDF file")
    parser.add_argument("range", help="Page range (e.g., 1-3 or 5)")
    parser.add_argument("--chunk-size", type=int, default=4, help="Number of pages to process per API request (default: 4)")
    parser.add_argument("--dpi", type=int, default=200, help="Resolution of the extracted images in DPI (default: 200)")
    parser.add_argument("--max-tokens", type=int, default=None, help="Maximum completion tokens per request (default: chunk_size * 1000)")

    args = parser.parse_args()
    analyze_pages(args.pdf, args.range, args.chunk_size, args.dpi, args.max_tokens)
