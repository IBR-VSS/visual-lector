import fitz
from visual_lector import textbox
from visual_lector.utils import encode_image

def extract_page(node, metadata):
    """
    Extracts text boxes and the page image.
    metadata must contain:
    - pdf_path
    - page_idx (0-based)
    - page_num (1-based)
    - dpi
    - pdf_mtime
    """
    doc = fitz.open(metadata["pdf_path"])
    page_with_boxes, boxes = textbox.get_page_image_with_boxes(
        doc, metadata["page_idx"], metadata["page_num"], dpi=metadata["dpi"]
    )
    
    for i, box in enumerate(boxes):
        box["box_id"] = i + 1

    return {
        "boxes": boxes,
        "image_b64": encode_image(page_with_boxes),
        "page_num": metadata["page_num"],
        "pdf_path": metadata["pdf_path"]
    }
