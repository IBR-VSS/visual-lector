import fitz
import math
from PIL import Image

def get_text_boxes(page):
    text_data = page.get_text("dict")
    # Initial boxes: each is a line with its own center as the sync_point
    boxes = []
    for block in text_data.get("blocks", []):
        if block.get("type") == 0:  # 0 indicates text
            for line in block.get("lines", []):
                bbox = list(line["bbox"])
                sync_point = [ (bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2 ]
                boxes.append({
                    "bbox": bbox,
                    "sync_point": sync_point
                })

    def boxes_near_v(b1, b2, max_dist=10):
        # Vertical distance: max(0, distance between closest y-edges)
        v_dist = max(0, b1[1] - b2[3], b2[1] - b1[3])
        return v_dist <= max_dist

    changed = True
    while changed:
        changed = False
        i = 0
        while i < len(boxes):
            j = i + 1
            while j < len(boxes):
                b1 = boxes[i]["bbox"]
                b2 = boxes[j]["bbox"]
                
                if boxes_near_v(b1, b2, 5):
                    # Merge j into i
                    new_bbox = [
                        min(b1[0], b2[0]),
                        min(b1[1], b2[1]),
                        max(b1[2], b2[2]),
                        max(b1[3], b2[3])
                    ]
                    boxes[i]["bbox"] = new_bbox
                    
                    sync_point = [ (new_bbox[0] + new_bbox[2]) / 2, (new_bbox[1] + new_bbox[3]) / 2 ]
                    boxes[i]['sync_point'] = sync_point


                    boxes.pop(j)
                    changed = True
                else:
                    j += 1
            i += 1
        
    # Sort boxes to assign sequential IDs (top to bottom, left to right)
    boxes.sort(key=lambda b: (b["bbox"][1], b["bbox"][0]))

    for box in boxes:
        box["text"] = page.get_text("text", clip=fitz.Rect(box["bbox"])).strip()

    return boxes

def draw_text_boxes(page, boxes, p_num):
    # Create a Shape object for drawing directly on the page
    shape = page.new_shape()
    
    # Draw the merged boxes and their IDs
    for i, box_data in enumerate(boxes):
        box_id = i + 1
        bbox = box_data["bbox"]
        rect = fitz.Rect(bbox)
        
        # Draw a red rectangle around the merged block
        shape.draw_rect(rect)
        shape.finish(color=(1, 0, 0), width=0.5)
        
        # Draw the ID in the left margin (e.g., at x=10)
        margin_x = 10
        # Place the text roughly at the top of the box
        margin_y = bbox[1] + 10
        
        # Use red color for the ID
        shape.insert_text((margin_x, margin_y), str(box_id), fontsize=12, color=(1, 0, 0))
    
    # Commit the shapes to the page
    shape.commit()

def get_page_image_with_boxes(doc, page_idx, p_num, dpi=200):
    page = doc[page_idx]
    boxes = get_text_boxes(page)
    draw_text_boxes(page, boxes, p_num)
    
    zoom = dpi / 72.0
    mat = fitz.Matrix(zoom, zoom)
    pix = page.get_pixmap(matrix=mat)
    
    # Convert fitz pixmap to PIL Image
    img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
    return img, boxes
