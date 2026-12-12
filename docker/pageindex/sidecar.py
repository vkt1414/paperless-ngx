"""PageIndex sidecar for Paperless-ngx.

Polls Paperless for documents, builds one PageIndex section tree per
document in the background, and answers chat questions by navigating the
tree. Stdlib HTTP server; the only third-party imports are httpx and the
pinned pageindex package, isolated in the adapter section below.

Endpoints:
  GET  /health                 -> {"ok": true}
  GET  /status                 -> {paperless_id: {...}, ...}
  GET  /status/<paperless_id>  -> {...}
  POST /chat {"q": str, "document_ids": [int, ...]}
       -> NDJSON stream: status events, answer, references
"""

import hashlib
import json
import os
from statistics import median
import threading
import time
import re
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx

PAPERLESS_URL = os.environ.get("PAPERLESS_URL", "http://webserver:8000").rstrip("/")
PAPERLESS_TOKEN = os.environ.get("PAPERLESS_TOKEN", "")
PAPERLESS_USERNAME = os.environ.get("PAPERLESS_USERNAME", "")
PAPERLESS_PASSWORD = os.environ.get("PAPERLESS_PASSWORD", "")
_token_cache = {"token": PAPERLESS_TOKEN}
LLAMA_BASE_URL = os.environ.get("LLAMA_BASE_URL", "http://llama:8080/v1").rstrip("/")
STORE = Path(os.environ.get("PAGEINDEX_STORE", "/data"))
POLL_SECONDS = int(os.environ.get("POLL_SECONDS", "30"))
PORT = int(os.environ.get("PORT", "8899"))
REQUEST_TIMEOUT = int(os.environ.get("REQUEST_TIMEOUT", "3600"))

REGISTRY_PATH = STORE / "registry.json"
_lock = threading.Lock()
_registry: dict = {}
_model_id: str | None = None


# ---------- registry ----------

def load_registry() -> dict:
    global _registry
    try:
        _registry = json.loads(REGISTRY_PATH.read_text())
    except (OSError, ValueError):
        _registry = {}
    return _registry


def save_registry() -> None:
    STORE.mkdir(parents=True, exist_ok=True)
    tmp = REGISTRY_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(_registry, indent=2))
    tmp.replace(REGISTRY_PATH)


def set_status(paperless_id: int, **fields) -> None:
    with _lock:
        entry = _registry.setdefault(str(paperless_id), {})
        entry.update(fields)
        entry["updated_at"] = time.time()
        save_registry()


# ---------- PageIndex adapter (only code touching upstream API) ----------

def _model() -> str:
    """Ask the LLM server what it serves; PageIndex routes via LiteLLM,
    which needs an explicit openai/ provider prefix."""
    global _model_id
    if _model_id:
        return _model_id if _model_id.startswith("openai/") else f"openai/{_model_id}"
    try:
        r = httpx.get(LLAMA_BASE_URL + "/models", timeout=10)
        r.raise_for_status()
        _model_id = r.json()["data"][0]["id"]
    except Exception:
        return "openai/default"
    return _model_id if _model_id.startswith("openai/") else f"openai/{_model_id}"


def _client():
    from pageindex import PageIndexClient

    backend = {"api_key": "x", "base_url": LLAMA_BASE_URL, "timeout": REQUEST_TIMEOUT}
    model = _model()
    return PageIndexClient(
        index={"model": model, "backend": backend, "storage_path": str(STORE / "trees")},
        chat={"model": model, "backend": backend},
    )


def build_tree(pdf_path: Path) -> str:
    """Index one PDF; returns the PageIndex doc_id."""
    return _client().submit_document(str(pdf_path))["doc_id"]


_CITE_RE = re.compile(
    r"<cite\b[^<>]*?(?:/>|>(?:[^<>]*?</cite>)?)"
    r"|<doc=[^<>]*?>"
    r"|</cite>",
    re.IGNORECASE)
# Plain-text fallback: MiniCPM sometimes writes "(page 10)" or
# "(pages 13, 14)" instead of a cite tag. Sources still need the page.
_PAGE_REF_RE = re.compile(
    r"\(\s*(?:pages?|pp?\.)\s*(\d+(?:\s*(?:[-–,]|and)\s*\d+)*)\s*\)",
    re.IGNORECASE)


def resolve_answer(client, answer: str, ready: dict, *, question="") -> tuple[str, list[dict]]:
    """Resolve each tag within the caller's scope. Keep the adjacent claim
    separate so values from other claims cannot produce highlights here."""
    ids = [e["pageindex_doc_id"] for e in ready.values()]
    evidence = {}
    native = {}
    previous = 0
    claim = ""
    markers = re.compile(f"{_CITE_RE.pattern}|{_PAGE_REF_RE.pattern}", re.I)
    for marker in markers.finditer(answer):
        before = answer[previous:marker.start()].strip()
        previous = marker.end()
        if before.strip(" ,;."):
            claim = re.split(r"\n|(?<=[.!?])\s+", before)[-1]
        tag = marker.group()
        plain = _PAGE_REF_RE.fullmatch(tag)
        if plain:
            pages = re.findall(r"\d+", plain[1])
        elif re.match(r"<cite\b", tag, re.I) and not re.search(r"\bdoc\s*=", tag, re.I):
            pages = re.findall(r"""\bpage=["']?(\d+)""", tag, re.I)
        else:
            pages = []
        if pages:
            cites = [{"doc_id": ids[0], "page": int(n)} for n in pages] if len(ids) == 1 else []
        else:
            cites = client.get_citations(tag, doc_id=ids)
        for cite in cites:
            matches = [pid for pid, e in ready.items()
                       if e["pageindex_doc_id"] == cite.get("doc_id")]
            if len(matches) != 1:
                continue
            pid = matches[0]
            page = cite["page"]
            if not 1 <= page <= (ready[pid].get("page_count") or 0):
                continue
            snippets = evidence.setdefault(pid, {}).setdefault(page, [])
            box = cite.get("box")
            if (isinstance(box, (list, tuple)) and len(box) == 4
                    and all(type(v) in (int, float) for v in box)
                    and 0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1):
                regions = native.setdefault((pid, page), [])
                if box not in regions:
                    regions.append(box)
            else:
                snippets.append(claim)

    # A single trailing citation often covers a whole list. Only widen the
    # search when there is one document, one page and no competing markers.
    clean = markers.sub("", answer)
    clean = re.sub(r"</?answer>", "", clean, flags=re.I)
    single = (len(ready) == 1 and sum(map(len, evidence.values())) == 1
              and len(list(markers.finditer(answer))) == 1)
    # A final attribution can be prose instead of a tag. Preserve its
    # wording and link only an explicit, unambiguous single-document page.
    if not evidence and len(ready) == 1 and not markers.search(answer):
        prose = clean.replace("**", "")
        pages = re.findall(r"\bfrom\s+page\s+(\d{1,6})\s+of\b", prose, re.I)
        if len(pages) == 1 and len(re.findall(r"\bpages?\s+\d", prose, re.I)) == 1:
            pid, entry = next(iter(ready.items()))
            page = int(pages[0])
            if 1 <= page <= (entry.get("page_count") or 0):
                evidence[pid] = {page: [clean]}
                single = True

    refs = []
    for pid, claims in evidence.items():
        boxes = []
        for page, snippets in claims.items():
            boxes.extend({"page": page, "box": region}
                         for region in native.get((pid, page), []))
            if not snippets:
                continue
            context = "\n".join(snippets)
            boxes.extend(find_boxes(int(pid), [page], context,
                                    prose=clean if single else context, question=question))
        refs.append({"id": int(pid), "title": ready[pid]["title"],
                     "pages": list(claims), "highlights": boxes})
    clean = re.sub(r"[ \t]{2,}", " ", clean)
    return re.sub(r" +([.,;:])", r"\1", clean).strip(), refs


def ask(question: str, ready: dict) -> tuple[str, list[dict]]:
    client = _client()
    ids = [e["pageindex_doc_id"] for e in ready.values()]
    answer = client.chat(
        question, doc_id=ids, citations=True,
        instructions="Place a citation immediately after each supported claim. "
                     "Where possible, include a short exact phrase in double quotes "
                     "before its citation. Preserve numbers and units verbatim.",
    )
    if not isinstance(answer, str):
        answer = "".join(map(str, answer))
    return resolve_answer(client, answer, ready, question=question)


def highlight_candidates(answer: str) -> list[str]:
    """Values worth boxing, best first. Unit-bearing and catalog-code
    values win; bare integers (assay names like 6800) and bare percents
    (95% CI boilerplate) are noise and only used if nothing better."""
    units = r"(?:IU/mL|hours?|hrs?|h|days?|weeks?|months?|µL|mL|L|°C)"
    num = r"\d[\d,.]*(?:[eE][+-]?\d+)?"
    quotes = re.findall(r'["“]([^"”\n]{8,160})["”]', answer)
    for quote in quotes:
        answer = answer.replace(quote, " ")
    strong = re.findall(rf"{num}\s?{units}\b|\d{{9,}}", answer)
    decimals = [d for d in re.findall(r"\d+\.\d+", answer)
                if not any(d in s for s in strong)]
    weak = re.findall(r"\d[\d,.]*\s?%", answer)
    out = []
    for cand in quotes + strong + decimals:
        cand = cand.strip()
        if len(cand) >= 3 and cand not in out:
            out.append(cand)
    if not out:
        out = [c.strip() for c in dict.fromkeys(weak)
               if len(c.strip()) >= 3]
    return out[:8]


def unique_span(words, candidate):
    """Match whole PDF tokens, allowing extraction gaps between letters.
    Keep every numeric boundary intact, including decimal punctuation.
    """
    def normalized(text):
        return re.sub(r"(?<=[A-Za-z]) +(?=[A-Za-z])", "", text)

    target = normalized(" ".join(candidate.split()).strip(".,;:()[]"))
    if not target:
        return []
    match = []
    for start, first in enumerate(words):
        if not first[4].lstrip(".,;:()[]").startswith(target[0]):
            continue
        text = ""
        for end in range(start, min(len(words), start + len(target))):
            word = words[end]
            if word[5] != first[5]:
                break
            text = (text + " " + word[4]).lstrip(" .,;:()[]")
            value = normalized(text)
            if value.rstrip(".,;:()[]") == target:
                if match:
                    return []
                match = words[start:end + 1]
                break
            if not target.startswith(value):
                break
    return match


def prose_spans(words, text):
    """Find distinctive, contiguous phrases. Never join PDF blocks or bullets."""
    def token(value):
        return value.strip('.,;:()[]“”"').casefold()

    tokens = [token(w[4]) for w in words]
    positions = {}
    for i, value in enumerate(tokens):
        if value:
            positions.setdefault(value, []).append(i)
    candidates = []
    for line in text[:8000].replace("**", "").splitlines():
        parts = [token(part) for part in line.split()]
        for i in range(len(parts) - 3):
            starts = positions.get(parts[i], [])
            if len(starts) > 64:
                continue
            for size in range(2, min(24, len(parts) - i) + 1):
                starts = [j for j in starts if j + size <= len(words)
                          and words[j][5] == words[j + size - 1][5]
                          and tokens[j + size - 1] == parts[i + size - 1]]
                if not starts:
                    break
                if len(starts) == 1 and size >= 4:
                    phrase = parts[i:i + size]
                    if sum(len(t) >= 5 and t.isalpha() for t in phrase) >= 2:
                        candidates.append((size, starts[0]))
    used = set()
    for size, start in sorted(candidates, reverse=True):
        indices = range(start, start + size)
        if used.isdisjoint(indices):
            used.update(indices)
            yield words[start:start + size]
        if len(used) >= 80:
            break


def excluded_lines(page, words, question):
    """Filter local matches without changing page references or native boxes."""
    excluded = set()
    if not re.search(r"\b(notes?|warnings?|cautions?|disclaimers?|notices?|precautions?)\b", question, re.I):
        labels = [w for w in words if re.fullmatch(
            r"(?:notes?|warning|caution|disclaimer|notice|important)[:：]?", w[4], re.I)
            and w[7] == 0]
        # Labels and text sometimes occupy separate blocks on the same row.
        blocks = {w[5] for w in words for label in labels
                  if w[5] == label[5] or
                  (w[0] >= label[0] and abs(w[3] - label[3]) < (label[3] - label[1]) * .45)}
        excluded.update(w[5:7] for w in words if w[5] in blocks)
    if words and not re.search(r"\b(headings?|titles?|section names?|headers?)\b", question, re.I):
        height = median(w[3] - w[1] for w in words)
        excluded.update(w[5:7] for w in words if w[3] - w[1] > height * 1.15)
        for block in page.get_text("dict", flags=0)["blocks"]:
            for index, line in enumerate(block.get("lines", [])):
                if all(span["flags"] & 16 for span in line["spans"]):
                    excluded.add((block["number"], index))
    return excluded


def find_boxes(pid: int, pages: list[int], answer: str, *, prose=None, question="") -> list[dict]:
    """Highlight boxes: locate answer values in the PDF text layer on
    cited pages. Deterministic, no vision model. Returns page + box
    fractions (x0,y0,x1,y1 in 0..1) for a frontend overlay."""
    pdf = STORE / "pdfs" / f"{pid}.pdf"
    if not pdf.exists() or not pages:
        return []
    try:
        import pymupdf as fitz  # PyMuPDF
    except ImportError:
        return []
    cands = highlight_candidates(answer)
    out = []
    with fitz.open(pdf) as doc:
        for page_no in pages:
            if not 1 <= page_no <= len(doc):
                continue
            page = doc[page_no - 1]
            w, h = page.rect.width, page.rect.height
            words = page.get_text("words", sort=True)
            spans = [unique_span(words, cand) for cand in cands]
            if not any(spans) or (prose and "\n" in prose):
                occupied = {w[5:8] for span in spans for w in span}
                for phrase in prose_spans(words, answer if prose is None else prose):
                    if occupied.isdisjoint(w[5:8] for w in phrase):
                        spans.append(phrase)
            excluded = excluded_lines(page, words, question) if any(spans) else set()
            for span in spans:
                if any(word[5:7] in excluded for word in span):
                    continue
                lines = {}
                for word in span:
                    line = word[5:7]
                    lines.setdefault(line, fitz.Rect(word[:4])).include_rect(word[:4])
                for line_rect in lines.values():
                    rect = (line_rect * page.rotation_matrix) & page.rect
                    if rect.is_empty:
                        continue
                    out.append({"page": page_no, "text": " ".join(v[4] for v in span).strip(".,;:()[]"),
                                "box": [round(v / scale, 5) for v, scale in
                                        zip(rect, (w, h, w, h))]})
    return out[:20]


# ---------- indexing progress ----------
# PageIndex submit_document blocks with no progress callback, so we only
# report what we actually know: state, page count, and elapsed time.
# No percent, no ETA. The learned seconds-per-page from completed builds
# is exposed as context, clearly labeled typical, never as a prediction
# for the document currently indexing.

def pdf_page_count(pdf: Path) -> int | None:
    try:
        import pymupdf as fitz  # PyMuPDF
        with fitz.open(pdf) as doc:
            return len(doc)
    except Exception:
        return None


def backfill_page_counts() -> None:
    """Older registry entries predate page_count; recover it from the
    stored PDFs so the learned rate works right after deploy."""
    for pid, entry in list(_registry.items()):
        if not entry.get("page_count"):
            count = pdf_page_count(STORE / "pdfs" / f"{pid}.pdf")
            if count:
                set_status(int(pid), page_count=count)


def learned_seconds_per_page() -> float | None:
    pages = seconds = 0.0
    for entry in _registry.copy().values():
        if entry.get("state") == "ready" and entry.get("page_count") \
                and entry.get("build_seconds"):
            pages += entry["page_count"]
            seconds += entry["build_seconds"]
    return seconds / pages if pages else None


def progress(entry: dict, now: float | None = None) -> dict:
    """Registry entry plus live progress fields for /status and chat."""
    out = dict(entry)
    if entry.get("state") != "indexing" or not entry.get("started_at"):
        return out
    elapsed = max(0.0, (now or time.time()) - entry["started_at"])
    out["elapsed_seconds"] = round(elapsed, 1)
    rate = learned_seconds_per_page()
    if rate:
        out["typical_seconds_per_page"] = round(rate, 2)
    return out


def indexing_text(entry: dict) -> str:
    p = progress(entry)
    text = f"Indexing '{p.get('title', '?')}'"
    if p.get("page_count"):
        text += f", {p['page_count']} pages"
    if p.get("elapsed_seconds") is not None:
        text += f", {int(p['elapsed_seconds'])}s elapsed"
    if p.get("typical_seconds_per_page"):
        text += f" (typical here: about {p['typical_seconds_per_page']}s/page)"
    return text + "..."


# ---------- Paperless polling / indexing ----------

def _paperless() -> httpx.Client:
    # Token if given, else log in with admin user/pass (compose bootstrap,
    # so a fresh `docker compose up` needs no manual token step).
    if not _token_cache["token"] and PAPERLESS_USERNAME:
        r = httpx.post(f"{PAPERLESS_URL}/api/token/",
                       json={"username": PAPERLESS_USERNAME,
                             "password": PAPERLESS_PASSWORD}, timeout=60)
        r.raise_for_status()
        _token_cache["token"] = r.json()["token"]
    return httpx.Client(
        base_url=PAPERLESS_URL,
        headers={"Authorization": f"Token {_token_cache['token']}"},
        timeout=60,
    )


def index_document(doc: dict) -> None:
    pid = doc["id"]
    title = doc.get("title") or f"document-{pid}"
    previous = _registry[str(pid)]
    set_status(pid, title=title, state="indexing", started_at=time.time())
    try:
        with _paperless() as client:
            r = client.get(f"/api/documents/{pid}/download/")
            r.raise_for_status()
            pdf = STORE / "pdfs" / f"{pid}.pdf"
            pdf.parent.mkdir(parents=True, exist_ok=True)
            digest = hashlib.sha256(r.content).hexdigest()
            tmp = pdf.with_suffix(".tmp")
            tmp.write_bytes(r.content)
            tmp.replace(pdf)
            if digest == previous.get("digest") and previous.get("pageindex_doc_id"):
                set_status(pid, state="ready", modified=doc["modified"], error=None)
                return
        count = pdf_page_count(pdf)
        if not count:
            raise ValueError("Unreadable PDF")
        set_status(pid, page_count=count)
        doc_id = build_tree(pdf)
        set_status(
            pid,
            state="ready",
            modified=doc["modified"],
            digest=digest,
            pageindex_doc_id=doc_id,
            build_seconds=round(time.time() - _registry[str(pid)]["started_at"], 1),
            error=None,
        )
        print(f"[pageindex] ready paperless={pid} title={title!r}", flush=True)
    except Exception as e:  # keep polling; surface failure in status
        traceback.print_exc()
        set_status(pid, state="failed", error=str(e)[:500])


def poll_once():
    docs = {}
    with _paperless() as client:
        page = 1
        while True:
            r = client.get("/api/documents/", params={
                "page_size": 100, "page": page, "ordering": "id",
                "fields": "id,title,modified",
            })
            r.raise_for_status()
            data = r.json()
            docs.update({str(d["id"]): d for d in data["results"]})
            if not data.get("next"):
                break
            page += 1

    # Invalidate every stale entry before starting any slow tree build.
    with _lock:
        for pid in list(_registry):
            if pid not in docs:
                del _registry[pid]
        for pid, doc in docs.items():
            entry = _registry.get(pid, {})
            if entry.get("state") != "ready" or entry.get("modified") != doc["modified"]:
                _registry[pid] = {**entry, "state": "queued", "title": doc["title"]}
        save_registry()
    for pid, doc in docs.items():
        if _registry[pid]["state"] == "queued":
            index_document(doc)


def poll_loop() -> None:
    load_registry()
    backfill_page_counts()
    while True:
        try:
            poll_once()
        except Exception:
            traceback.print_exc()
        time.sleep(POLL_SECONDS)


# ---------- HTTP ----------

class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # quieter logs
        print(f"[pageindex] {self.command} {self.path}", flush=True)

    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/health":
            self._json({"ok": True})
        elif self.path == "/status":
            with _lock:
                status = {pid: progress(e) for pid, e in _registry.items()}
            self._json(status)
        elif self.path.startswith("/status/"):
            pid = self.path.rsplit("/", 1)[-1]
            entry = _registry.get(pid)
            self._json(progress(entry) if entry else {"state": "unknown"},
                       200 if entry else 404)
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self):
        if self.path != "/chat":
            self._json({"error": "not found"}, 404)
            return
        length = int(self.headers.get("Content-Length") or 0)
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            self._json({"error": "bad json"}, 400)
            return
        wanted = payload.get("document_ids") if isinstance(payload, dict) else None
        if not isinstance(wanted, list) or not wanted or any(
            type(i) is not int or i <= 0 for i in wanted
        ):
            self._json({"error": "Explicit document IDs required"}, 400)
            return
        question = payload.get("q", "")
        with _lock:
            entries = {str(i): _registry.get(str(i), {"state": "queued"}).copy()
                       for i in wanted}

        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.end_headers()

        def emit(obj):
            self.wfile.write((json.dumps(obj) + "\n").encode())
            self.wfile.flush()

        ready = {p: e for p, e in entries.items() if e.get("state") == "ready"}
        pending = {p: e for p, e in entries.items() if e.get("state") != "ready"}
        for pid, e in pending.items():
            emit({"type": "status", "text": indexing_text(e)})
        if not ready:
            emit({"type": "answer",
                  "text": "No indexed documents yet. Indexing is in progress, "
                          "check /status and try again shortly."})
            return
        # Codex-style working indicator: elapsed timer,
        # heartbeat every 5s while the model works in a thread.
        import queue as _queue

        result: _queue.Queue = _queue.Queue()

        def _work():
            try:
                result.put(("ok", ask(question, ready)))
            except Exception as e:  # noqa: BLE001
                result.put(("err", e))

        threading.Thread(target=_work, daemon=True).start()
        started = time.time()
        while True:
            try:
                kind, value = result.get(timeout=5)
                break
            except _queue.Empty:
                elapsed = int(time.time() - started)
                emit({"type": "status",
                      "text": f"Waiting for PageIndex... "
                              f"({elapsed}s)"})
        if kind == "err":
            traceback.print_exception(value)
            emit({"type": "error", "text": "PageIndex chat failed."})
            return
        answer, refs = value
        with _lock:
            changed = any(_registry.get(pid) != entry for pid, entry in ready.items())
        if changed:
            emit({"type": "answer", "text": "Documents changed. Please retry."})
            return
        emit({"type": "status", "text": f"Done in {int(time.time() - started)}s"})
        if pending:
            answer += f"\n\n_{len(pending)} document(s) were unavailable for this answer._"
        emit({"type": "answer", "text": answer})
        emit({"type": "references", "references": refs})


def main() -> None:
    STORE.mkdir(parents=True, exist_ok=True)
    threading.Thread(target=poll_loop, daemon=True).start()
    print(f"[pageindex] listening on :{PORT}, paperless={PAPERLESS_URL}, "
          f"llama={LLAMA_BASE_URL}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
