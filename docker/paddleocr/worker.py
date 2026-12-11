from http.server import BaseHTTPRequestHandler, HTTPServer
import json

import cv2
import numpy as np
from paddleocr import PaddleOCR


model = PaddleOCR(
    device="cpu",
    cpu_threads=2,
    enable_mkldnn=False,
    text_detection_model_name="PP-OCRv6_medium_det",
    text_detection_model_dir="/opt/models/PP-OCRv6_medium_det",
    text_recognition_model_name="PP-OCRv6_medium_rec",
    text_recognition_model_dir="/opt/models/PP-OCRv6_medium_rec",
    text_det_limit_side_len=1280,
    text_det_limit_type="max",
    text_recognition_batch_size=2,
    use_doc_orientation_classify=False,
    use_doc_unwarping=False,
    use_textline_orientation=False,
)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200 if self.path == "/health" else 404)
        self.end_headers()

    def do_POST(self):
        if self.path != "/ocr":
            self.send_error(404)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 100 * 1024 * 1024:
                self.send_error(413)
                return
            image = cv2.imdecode(np.frombuffer(self.rfile.read(size), dtype=np.uint8), cv2.IMREAD_COLOR)
            if image is None:
                self.send_error(400)
                return
            result = next(model.predict_iter(image)).json["res"]
            lines = [
                [text, list(map(int, box)), float(confidence)]
                for text, box, confidence in zip(
                    result["rec_texts"], result["rec_boxes"], result["rec_scores"], strict=True
                )
                if text.strip()
            ]
        except Exception as exc:
            print(f"OCR failed: {type(exc).__name__}", flush=True)
            self.send_error(500)
            return
        payload = json.dumps(lines).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


HTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
