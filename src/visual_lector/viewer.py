import http.server
import socketserver
import json
import os
import argparse
import urllib.parse
import subprocess
import re

PORT = 5001
PDF_PATH = ""
DATA_DIR = ""

def get_last_line(filepath):
    try:
        with open(filepath, 'r') as f:
            return sum(1 for line in f)
    except:
        return -1

def run_synctex(pdf_path, page, x_pt, y_pt):
    cmd = ["synctex", "edit", "-o", f"{page}:{x_pt}:{y_pt}:{pdf_path}"]
    print(" ".join(cmd))
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, check=True)
        stdout = result.stdout
        print(stdout)
        match = re.search(r"Input:(.*?)\nLine:(\d+)", stdout)
        if match:
            return match.group(1), int(match.group(2))
    except (FileNotFoundError, subprocess.CalledProcessError) as e:
        print(e)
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
                match = re.search(r"LINE:(.*?):(\d+)", line)
                if match:
                    original_file = match.group(1)
                    original_line = int(match.group(2))
                    # Resolve relative path if necessary
                    if not os.path.isabs(original_file):
                        tex_dir = os.path.dirname(tex_file)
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
            # If we successfully read the file and it doesn't point to the very last line, accept it.
            if last_line != -1 and tex_line < last_line:
                return tex_file, tex_line
            # If it's the last try or we can't determine the last line, just return what we have
            if dx == wobble_offsets[-1][0] and dy == wobble_offsets[-1][1]:
                return tex_file, tex_line
    return None, None

def update_finding_in_data(page_data, issue, box_id, lector_type, done):
    if not isinstance(page_data, dict):
        # Legacy list format
        updated = False
        for f in page_data:
            if f.get("issue") == issue and f.get("box_id") == box_id and f.get("type") == lector_type:
                f["done"] = done
                updated = True
        return updated

    # Check if it's wrapped by ArtifactStore
    actual_data = page_data.get("data") if ("data" in page_data and "fingerprint" in page_data) else page_data

    # Update specific lector results
    updated = False
    if lector_type in actual_data:
        lector_obj = actual_data[lector_type]
        if isinstance(lector_obj, dict):
            # Check both 'results' and 'findings'
            for key in ["results", "findings"]:
                findings_list = lector_obj.get(key, [])
                for f in findings_list:
                    if f.get("issue") == issue and f.get("box_id") == box_id and f.get("type") == lector_type:
                        f["done"] = done
                        updated = True
                if updated: break
    
    return updated

def assemble_findings(data_dir):
    all_findings = []
    if os.path.exists(data_dir):
        # Only match consolidated page_N.json files, not page_N_artifact.json
        page_pattern = re.compile(r"^page_\d+\.json$")
        for filename in sorted(os.listdir(data_dir)):
            if page_pattern.match(filename):
                with open(os.path.join(data_dir, filename), "r") as f:
                    try:
                        page_data = json.load(f)
                    except json.JSONDecodeError:
                        continue
                        
                    if isinstance(page_data, dict):
                        # ArtifactStore might wrap it in {"data": ..., "fingerprint": ...}
                        # But our legacy compatibility layer in cli.py writes the raw data.
                        if "data" in page_data and "fingerprint" in page_data:
                            page_data = page_data["data"]

                        extract = page_data.get("extract", {})
                        boxes = extract.get("boxes", [])
                        # box_id is numerical index again
                        boxes_map = {b["box_id"]: b for b in boxes if "box_id" in b}
                        
                        # Dynamically discover all lector results
                        for key, lector_obj in page_data.items():
                            if key == "extract" or not isinstance(lector_obj, dict):
                                continue
                                
                            lector_findings = lector_obj.get("results")
                            if lector_findings is None:
                                lector_findings = lector_obj.get("findings")
                            
                            if lector_findings is None:
                                continue
                                
                            for finding in lector_findings:
                                # Enrich finding with box data on the fly
                                box_id = finding.get("box_id")
                                if box_id in boxes_map:
                                    box = boxes_map[box_id]
                                    finding.update({
                                        "bbox": box.get("bbox"),
                                        "sync_point": box.get("sync_point")
                                    })
                                all_findings.append(finding)
                    else:
                        # Legacy support
                        all_findings.extend(page_data)
    return all_findings

class Handler(http.server.SimpleHTTPRequestHandler):
    def do_GET(self):
        parsed_path = urllib.parse.urlparse(self.path)
        path = parsed_path.path

        if path == "/":
            self.send_response(200)
            self.send_header("Content-type", "text/html")
            self.end_headers()
            template_path = os.path.join(os.path.dirname(__file__), "templates", "index.html")
            with open(template_path, "r") as f:
                content = f.read()
            content = content.replace("{{ pdf_path }}", os.path.basename(PDF_PATH))
            self.wfile.write(content.encode())
            return
        
        if path == "/api/findings":
            self.send_response(200)
            self.send_header("Content-type", "application/json")
            self.end_headers()
            all_findings = assemble_findings(DATA_DIR)
            self.wfile.write(json.dumps(all_findings).encode())
            return

        if path.startswith("/pdf/"):
            # Serve the PDF from its location
            filename = urllib.parse.unquote(path[5:])
            pdf_dir = os.path.dirname(os.path.abspath(PDF_PATH))
            full_path = os.path.join(pdf_dir, filename)
            if os.path.exists(full_path):
                self.send_response(200)
                self.send_header("Content-type", "application/pdf")
                self.end_headers()
                with open(full_path, "rb") as f:
                    self.wfile.write(f.read())
            else:
                self.send_error(404, "File not found")
            return

        return super().do_GET()

    def do_POST(self):
        content_length = int(self.headers["Content-Length"])
        post_data = self.rfile.read(content_length)
        data = json.loads(post_data.decode())

        if self.path == "/api/update_finding":
            page = data.get("page")
            issue = data.get("issue")
            box_id = data.get("box_id")
            lector_type = data.get("type")
            done = data.get("done")

            page_file = os.path.join(DATA_DIR, f"page_{page}.json")
            if os.path.exists(page_file):
                with open(page_file, "r") as f:
                    page_data = json.load(f)
                
                if update_finding_in_data(page_data, issue, box_id, lector_type, done):
                    with open(page_file, "w") as f:
                        json.dump(page_data, f, indent=2)
            
            self.send_response(200)
            self.send_header("Content-type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"status": "ok"}).encode())
            return

        if self.path == "/api/synctex_click":
            page = data.get("page")
            x_pt = data.get("x_pt")
            y_pt = data.get("y_pt")
            
            tex_file, tex_line = resolve_synctex(PDF_PATH, page, x_pt, y_pt)
            orig_file, orig_line = resolve_original_source(tex_file, tex_line)
            
            open_file, open_line = (orig_file, orig_line) if orig_file else (tex_file, tex_line)

            if open_file and open_line:
                try:
                    #subprocess.run(["emacsclient", "-n", f"+{open_line}", open_file])
                    pass
                except FileNotFoundError:
                    print(f"Opening {open_file} at line {open_line}")
                    
            self.send_response(200)
            self.send_header("Content-type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({
                "status": "ok", 
                "tex_file": tex_file, "tex_line": tex_line,
                "original_file": orig_file, "original_line": orig_line
            }).encode())
            return

        if self.path == "/api/open_tex":
            tex_file = data.get("tex_file")
            tex_line = data.get("tex_line")
            
            if tex_file and tex_line:
                try:
                    # Prefer Emacs
                    # subprocess.run(["emacsclient", "-n", f"+{tex_line}", tex_file])
                    pass
                except FileNotFoundError:
                    # Fallback to general open
                    print(f"Opening {tex_file} at line {tex_line}")
                    # Could also try 'xdg-open' or similar, but often editor is specific.
            
            self.send_response(200)
            self.send_header("Content-type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"status": "ok"}).encode())
            return

        self.send_error(404)

def run_server(pdf_path):
    global PDF_PATH, DATA_DIR
    PDF_PATH = pdf_path
    DATA_DIR = f"{pdf_path}_data"

    socketserver.TCPServer.allow_reuse_address = True
    with socketserver.TCPServer(("", PORT), Handler) as httpd:
        print(f"Serving at http://localhost:{PORT}")
        httpd.serve_forever()

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("pdf", help="Path to the PDF file")
    args = parser.parse_args()
    run_server(args.pdf)

if __name__ == "__main__":
    main()
