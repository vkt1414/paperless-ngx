"""Use local PaddleOCR for recognition and OCRmyPDF for the searchable archive."""

import json
from pathlib import Path
from urllib.request import Request, urlopen

from PIL import Image
from ocrmypdf import OcrElement, hookimpl
from ocrmypdf.builtin_plugins.tesseract_ocr import TesseractOcrEngine
from ocrmypdf.models.ocr_element import BoundingBox, OcrClass


class PaddleOcrEngine(TesseractOcrEngine):
    """Keep Tesseract's orientation and deskew helpers."""

    def __str__(self):
        return "PaddleOCR PP-OCRv6 Medium"

    @staticmethod
    def creator_tag(options):
        return "OCRmyPDF + PaddleOCR PP-OCRv6 Medium"

    @staticmethod
    def supports_generate_ocr():
        return True

    @staticmethod
    def generate_ocr(input_file, options, page_number=0):
        input_file = Path(input_file)
        request = Request(
            "http://paddleocr:8080/ocr", data=input_file.read_bytes(), method="POST"
        )
        with urlopen(request, timeout=600) as response:
            recognized = json.load(response)
        with Image.open(input_file) as image:
            width, height = image.size
            dpi = image.info.get("dpi", (300, 300))[0]

        lines = []
        for text, coordinates, confidence in recognized:
            box = BoundingBox(*coordinates)
            word = OcrElement(OcrClass.WORD, bbox=box, text=text, confidence=confidence)
            lines.append(OcrElement(OcrClass.LINE, bbox=box, children=[word]))

        page_box = BoundingBox(0, 0, width, height)
        paragraph = OcrElement(OcrClass.PARAGRAPH, bbox=page_box, children=lines)
        page = OcrElement(
            OcrClass.PAGE, bbox=page_box, children=[paragraph], dpi=dpi,
            page_number=page_number,
        )
        return page, "\n".join(text for text, _, _ in recognized)


@hookimpl(tryfirst=True)
def get_ocr_engine(options):
    if options is None or options.ocr_engine == "auto":
        return PaddleOcrEngine()
    return None
