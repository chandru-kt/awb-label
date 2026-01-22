import os
import re
import io
import uuid
import pandas as pd
import fitz
from PIL import Image
import pytesseract
from pypdf import PdfReader, PdfWriter
from flask import Flask, render_template, request, send_from_directory
import os
import shutil

app = Flask(__name__)

UPLOAD_FOLDER = "uploads"
OUTPUT_FOLDER = "outputs"

os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(OUTPUT_FOLDER, exist_ok=True)
# BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# TESSERACT_PATH = os.path.join(BASE_DIR, "Tesseract-OCR", "tesseract.exe")
# TESSDATA_PATH = os.path.join(BASE_DIR, "Tesseract-OCR", "tessdata")

# pytesseract.pytesseract.tesseract_cmd = TESSERACT_PATH
# os.environ["TESSDATA_PREFIX"] = TESSDATA_PATH
tesseract_path = shutil.which("tesseract")
if not tesseract_path:
    raise RuntimeError("Tesseract is not installed. Install it using apt-get in Render build command.")

pytesseract.pytesseract.tesseract_cmd = tesseract_path
def get_lr_order_from_excel(excel_path, col_name="lr_number"):
    df = pd.read_excel(excel_path)

    if col_name not in df.columns:
        raise ValueError(f"Column '{col_name}' not found. Available columns: {df.columns.tolist()}")

    lr_list = (
        df[col_name]
        .dropna()
        .astype(str)
        .str.strip()
        .tolist()
    )

    lr_order = [int(x) for x in lr_list if x.isdigit()]
    return lr_order


def build_lr_box_mapping(pdf_path):
    doc = fitz.open(pdf_path)
    lr_pages = {}

    for page_index in range(doc.page_count):
        page = doc.load_page(page_index)
        pix = page.get_pixmap(dpi=200)
        img = Image.open(io.BytesIO(pix.tobytes("png")))

        text = pytesseract.image_to_string(img, config="--psm 6")

        lr_match = re.search(r"LRN:\s*(\d+)", text)
        box_match = re.search(r"Box\s*:\s*(\d+)\s*/\s*(\d+)", text, re.IGNORECASE)

        if not lr_match:
            continue

        lr = int(lr_match.group(1))

        box_num = 1
        box_total = 1
        if box_match:
            box_num = int(box_match.group(1))
            box_total = int(box_match.group(2))

        lr_pages.setdefault(lr, []).append({
            "page": page_index,
            "box_num": box_num,
            "box_total": box_total
        })

    return lr_pages


def build_lr_page_mapping(pdf_path):
    doc = fitz.open(pdf_path)
    lr_to_page = {}

    for page_index in range(doc.page_count):
        page = doc.load_page(page_index)
        pix = page.get_pixmap(dpi=200)
        img = Image.open(io.BytesIO(pix.tobytes("png")))

        text = pytesseract.image_to_string(img, config="--psm 6")

        lr_match = re.search(r"LRN:\s*(\d+)", text)
        if lr_match:
            lr = int(lr_match.group(1))
            lr_to_page[lr] = page_index

    return lr_to_page


def create_sorted_label_pdf(label_pdf_path, lr_order, out_path):
    lr_pages = build_lr_box_mapping(label_pdf_path)

    reader = PdfReader(label_pdf_path)
    writer = PdfWriter()

    found_pages = 0
    missing_lrs = []

    for lr in lr_order:
        if lr not in lr_pages:
            missing_lrs.append(lr)
            continue

        pages_info = sorted(lr_pages[lr], key=lambda x: x["box_num"])
        for info in pages_info:
            writer.add_page(reader.pages[info["page"]])
            found_pages += 1

    with open(out_path, "wb") as f:
        writer.write(f)

    return found_pages, missing_lrs


def create_sorted_doc_pdf(doc_pdf_path, lr_order, out_path):
    lr_to_page = build_lr_page_mapping(doc_pdf_path)

    reader = PdfReader(doc_pdf_path)
    writer = PdfWriter()

    found_pages = 0
    missing_lrs = []

    for lr in lr_order:
        if lr not in lr_to_page:
            missing_lrs.append(lr)
            continue

        writer.add_page(reader.pages[lr_to_page[lr]])
        found_pages += 1

    with open(out_path, "wb") as f:
        writer.write(f)

    return found_pages, missing_lrs


@app.route("/")
def index():
    return render_template("index.html", label_file=None, doc_file=None)


@app.route("/process", methods=["POST"])
def process_files():
    excel_file = request.files.get("excel")
    label_pdf = request.files.get("label_pdf")
    doc_pdf = request.files.get("doc_pdf")

    if not excel_file or not label_pdf or not doc_pdf:
        return "All 3 files are required (Excel, Label PDF, Document PDF)", 400

    session_id = str(uuid.uuid4())

    excel_path = os.path.join(UPLOAD_FOLDER, f"{session_id}_excel.xlsx")
    label_path = os.path.join(UPLOAD_FOLDER, f"{session_id}_label.pdf")
    doc_path = os.path.join(UPLOAD_FOLDER, f"{session_id}_doc.pdf")

    excel_file.save(excel_path)
    label_pdf.save(label_path)
    doc_pdf.save(doc_path)

    lr_order = get_lr_order_from_excel(excel_path, col_name="lr_number")
    total_excel_lr = len(lr_order)

    label_out = f"{session_id}_labels_sorted.pdf"
    doc_out = f"{session_id}_docs_sorted.pdf"

    label_out_path = os.path.join(OUTPUT_FOLDER, label_out)
    doc_out_path = os.path.join(OUTPUT_FOLDER, doc_out)

    # Generate PDFs + Missing list
    label_found_pages, label_missing = create_sorted_label_pdf(label_path, lr_order, label_out_path)
    doc_found_pages, doc_missing = create_sorted_doc_pdf(doc_path, lr_order, doc_out_path)

    return render_template(
        "index.html",
        label_file=label_out,
        doc_file=doc_out,

        total_excel_lr=total_excel_lr,

        label_found_pages=label_found_pages,
        label_missing=label_missing,
        label_missing_count=len(label_missing),

        doc_found_pages=doc_found_pages,
        doc_missing=doc_missing,
        doc_missing_count=len(doc_missing),
    )


@app.route("/download/<filename>")
def download_file(filename):
    return send_from_directory(OUTPUT_FOLDER, filename, as_attachment=True)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
