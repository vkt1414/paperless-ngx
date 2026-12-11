# PaddleOCR instead of Tesseract for scan recognition

This is an opt-in alternative OCR engine for Paperless-ngx. It keeps the
normal Paperless and OCRmyPDF pipeline, but replaces Tesseract's text
recognition with a local PaddleOCR PP-OCRv6 Medium worker. Tesseract's
orientation and deskew helpers still run. Everything stays on your own
machine: the worker is a small HTTP service on the private Compose network,
and no document content leaves the host.

## How it works

- `paperless_paddle.py` is an OCRmyPDF plugin. It registers an OCR engine
  that subclasses OCRmyPDF's Tesseract engine, so page preprocessing
  (orientation, deskew) is unchanged, but `generate_ocr` sends the page
  image to the worker and builds the searchable text layer from the
  recognized lines, boxes, and confidences.
- `worker.py` is the recognition service. It loads the PP-OCRv6 Medium
  detection and recognition models once and answers `POST /ocr` with JSON
  lines of `[text, [x0, y0, x1, y1], confidence]`. `GET /health` is the
  readiness probe.
- `Dockerfile.worker` builds the worker image (PaddlePaddle 3.2.2,
  PaddleOCR 3.8.0, CPU inference).
- `Dockerfile.paperless` layers the plugin onto the published Paperless
  image. Pin the base image digest to the release you run.
- `compose.override.example.yaml` adds the `paddleocr` service next to
  `webserver` and points Paperless at the plugin through
  `PAPERLESS_OCR_USER_ARGS`.

## Setup

1. Download the PP-OCRv6 Medium models into this directory (they are not
   stored in the repository):

   ```sh
   mkdir -p models
   # place the two model folders here:
   #   models/PP-OCRv6_medium_det
   #   models/PP-OCRv6_medium_rec
   ```

   If you have run PaddleOCR locally before, the folders are usually in
   `~/.paddlex/official_models/`.

2. Build both images from this directory:

   ```sh
   docker build -f Dockerfile.worker -t paperless-paddleocr-worker:3.8 .
   docker build -f Dockerfile.paperless -t paperless-with-paddle:3.6.0 .
   ```

3. Copy `compose.override.example.yaml` next to your Paperless
   `compose.yaml` as `compose.override.yaml`, then start as usual:

   ```sh
   docker compose up -d --wait
   ```

   Docker Compose reads the override automatically. Upload a scan through
   the regular Paperless upload button; wherever Paperless runs OCR,
   PaddleOCR now does the recognition and OCRmyPDF creates the searchable
   archive and plain-text output.

## Reverting to Tesseract

Run Compose with only the base file. This uses the same data and media
volumes:

```sh
docker compose -f compose.yaml up -d --wait
```

Existing documents keep their stored text unless explicitly reprocessed.

## Notes and limits

- Configured for upright scans and local CPU inference (2 threads).
  Document orientation classification and unwarping are off in the worker;
  OCRmyPDF's Tesseract helpers handle orientation and deskew before
  recognition.
- PDFs with working selectable text should use the normal Paperless
  import path. This engine matters for scans where Paperless runs OCR.
- Verified on an Apple Silicon Mac (Colima) with Paperless-ngx 3.6.0:
  an image-only scan was imported, recognized by PaddleOCR, and found by
  full-text search and the native chat.
