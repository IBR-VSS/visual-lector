import os
import re
import subprocess
import logging

def get_last_line(filepath):
    try:
        with open(filepath, 'r') as f:
            return sum(1 for line in f)
    except:
        return -1

def run_synctex(pdf_path, page, x_pt, y_pt):
    cmd = ["synctex", "edit", "-o", f"{page}:{x_pt}:{y_pt}:{pdf_path}"]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, check=True)
        stdout = result.stdout
        match = re.search(r"Input:(.*?)\nLine:(\d+)", stdout)
        if match:
            return match.group(1), int(match.group(2))
    except (FileNotFoundError, subprocess.CalledProcessError):
        pass
    return None, None

def resolve_original_source(tex_file, tex_line):
    """Searches backwards from tex_line for a % LINE:path:line comment."""
    if not tex_file or tex_line is None:
        return None, None
    try:
        with open(tex_file, 'r') as f:
            lines = f.readlines()
            for i in range(min(len(lines), tex_line) - 1, -1, -1):
                line = lines[i].strip()
                match = re.search(r"% LINE:(.*?):(\d+)", line)
                if match:
                    original_file = match.group(1)
                    original_line = int(match.group(2))
                    if not os.path.isabs(original_file):
                        tex_dir = os.path.dirname(tex_file.replace("/build/", "/./"))
                        original_file = os.path.abspath(os.path.join(tex_dir, original_file))
                    return original_file, original_line
    except Exception as e:
        logging.error(f"Error resolving original source: {e}")
    return None, None

def resolve_synctex(pdf_path, page, x_pt, y_pt):
    """Maps PDF coordinates via synctex to LaTeX Source Lines with wobbling."""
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

def synctex_task(node, lector_data, extract_data):
    """
    lector_data: output from get_lector_compute_func or get_watchmen_compute_func
    extract_data: output from extract_page (contains boxes with coordinates and pdf_path)
    """
    findings = lector_data.get("findings", [])
    if not findings:
        return {"findings": []}
        
    pdf_path = extract_data["pdf_path"]
    p_num = extract_data["page_num"]
    boxes = extract_data["boxes"]
    
    # Map box_id to its box for quick lookup
    box_map = {box["box_id"]: box for box in boxes if "box_id" in box}
    
    enriched_findings = []
    for f in findings:
        new_f = dict(f)
        box_id = new_f.get("box_id")
        
        tex_file, tex_line, orig_file, orig_line = None, None, None, None
        
        try:
            box_id_int = int(box_id) if box_id is not None else None
            target_box = box_map.get(box_id_int)
            
            if target_box:
                x_pt, y_pt = map(int, target_box["sync_point"])
                tex_file, tex_line = resolve_synctex(pdf_path, p_num, x_pt, y_pt)
                orig_file, orig_line = resolve_original_source(tex_file, tex_line)
        except (ValueError, TypeError):
            pass
            
        new_f["tex_file"] = tex_file
        new_f["tex_line"] = tex_line
        new_f["original_file"] = orig_file
        new_f["original_line"] = orig_line
        new_f["done"] = False
        
        enriched_findings.append(new_f)
        
    return {
        "findings": enriched_findings,
        "lector_type": lector_data.get("lector_type")
    }
