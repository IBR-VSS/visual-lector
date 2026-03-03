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
from pdf2image import convert_from_path
from PIL import Image, ImageDraw, ImageFont

from pdf2image import convert_from_path

def get_api_key():
    """Retrieves the OpenAI API key from .netrc."""
    try:
        n = netrc.netrc()
        _, _, api_key = n.authenticators("api.openai.com")
        return api_key
    except (FileNotFoundError, TypeError):
        raise RuntimeError("Credentials for api.openai.com not found in .netrc")

def get_font(size):
    for font_name in ["arial.ttf", "DejaVuSans.ttf", "LiberationSans-Regular.ttf", "FreeSans.ttf"]:
        try:
            return ImageFont.truetype(font_name, size)
        except IOError:
            continue
    return ImageFont.load_default()

def add_margin_scale(image, dpi):
    """Fügt einen linken Rand mit einer vertikalen Skala in TeX-Punkten hinzu."""
    width, height = image.size
    pt_to_px = dpi / 72.27
    
    margin_px = int(40 * pt_to_px)
    new_width = width + margin_px
    new_image = Image.new("RGB", (new_width, height), "white")
    new_image.paste(image, (margin_px, 0))
    
    draw = ImageDraw.Draw(new_image)
    font = get_font(int(10 * pt_to_px))
    
    max_pt = int(height / pt_to_px)
    for pt in range(0, max_pt, 25):
        y_px = int(pt * pt_to_px)
        draw.line([(margin_px - int(10 * pt_to_px), y_px), (margin_px, y_px)], fill="red", width=2)
        draw.text((5, y_px - int(6 * pt_to_px)), str(pt), fill="red", font=font)
        
    return new_image

def resolve_synctex(pdf_path, page, y_pt, width_pt):
    """Mappt PDF-Koordinaten via synctex auf LaTeX Source Lines."""
    x_pt = int(width_pt / 2) # Heuristik: X in der Seitenmitte
    cmd = ["synctex", "edit", "-o", f"{page}:{x_pt}:{y_pt}:{pdf_path}"]
    print(" ".join(cmd))
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, check=True)
        stdout = result.stdout
        print(stdout)
        match_line = re.search(r"Line:(\d+)", stdout)
        match_file = re.search(r"Input:(.+)", stdout)
        if match_line and match_file:
            return match_file.group(1), int(match_line.group(1))
    except (FileNotFoundError, subprocess.CalledProcessError) as e:
        print(e)
        pass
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

    # Convert PDF pages to images with the specified resolution
    pages = convert_from_path(pdf_path, first_page=start, last_page=end, dpi=dpi)

    page_width_pt = pages[0].width / (dpi / 72.27) if pages else 300

    # Process pages in chunks
    for chunk_start in range(0, len(pages), chunk_size):
        chunk_pages = pages[chunk_start:chunk_start + chunk_size]
        current_page_offset = start + chunk_start

        user_content = []
    
        for i, page in enumerate(chunk_pages):
            current_page_num = current_page_offset + i
            page_with_scale = add_margin_scale(page, dpi)
            base64_image = encode_image(page_with_scale)
            user_content += [
                {"type": "text", "text": f"Review page {current_page_num}. Use the red scale on the left (in TeX points) for the 'y_pt' coordinate."},
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/jpeg;base64,{base64_image}"}
                },
            ]
        
        # Calculate tokens dynamically if not explicitly provided
        tokens = max_tokens if max_tokens is not None else len(chunk_pages) * 1000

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
                y_pt = finding.get("y_pt")
                issue = finding.get("issue")
                
                tex_file, tex_line = resolve_synctex(pdf_path, p_num, y_pt, page_width_pt)
                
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

                for finding in findings:
                    issue = finding.get("issue")
                    y_pt = finding.get("y_pt")
                    tex_file = finding.get("tex_file")
                    tex_line = finding.get("tex_line")
                    if tex_file and tex_line:
                        print(f"- [{tex_file}:{tex_line}] (Seite {p_num}, Y:{y_pt}pt) {issue}")
                    else:
                        print(f"- [Seite {p_num}, Y:{y_pt}pt] {issue}")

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
