# PageIndex chat for Paperless-ngx (sidecar)

Opt-in PageIndex chat engine for Paperless-ngx. Design goals, in order:

1. **Seamless UX.** Same top-right chat in the Paperless UI. No second app,
   no second login, nothing new to learn.
2. **Maintainable against both upstreams.** Build Paperless from this fork.
   PageIndex is a pinned pip dependency. Updates on either side should be
   a version bump plus the eval, not a merge fight.
3. **Visible status.** Indexing progress and "working on a response" state
   are always shown, never a silent hang.
4. **All local.** Documents, trees, and LLM calls stay on your hardware.
   The LLM is any OpenAI-compatible endpoint (llama.cpp tested with
   MiniCPM5-2B).

## Architecture

```
Paperless UI --chat--> Paperless (fork UI + chat routing)
                              |  PAPERLESS_AI_CHAT_ENGINE=pageindex
                              v
                       pageindex sidecar (this folder)
                         |            |
                    Paperless API   llama.cpp (MiniCPM5-2B)
                    (poll + fetch)  (tree build + chat)
```

- **Sidecar** (`sidecar.py`, own container): polls the Paperless API for
  documents, downloads the archived PDF (which carries the OCR text layer,
  e.g. from the PaddleOCR engine), builds one PageIndex section tree per
  document in the background, and answers chat questions by navigating the
  tree. Status per document: `queued`, `indexing`, `ready`, `failed`.
- **Routing patch** (Paperless side, not in this folder): all Paperless
  chat funnels through `stream_chat_with_documents()` in
  `src/paperless_ai/chat.py`. The patch checks
  `PAPERLESS_AI_CHAT_ENGINE` at the top of that one function. Default off
  means the native LlamaIndex path runs unchanged. On, it delegates to the
  sidecar and yields status chunks, answer chunks, and the same metadata
  trailer the UI already renders, with page numbers added to references.
  If unavailable, chat asks you to retry and never switches engines. The caller already
  permission-filters the document set, and only those document ids are
  passed to the sidecar.
- **PageIndex** is installed from PyPI at a pinned version
  (`requirements.txt`). The only code that touches its API is the adapter
  section of `sidecar.py` (`PageIndexClient`, `submit_document`, `chat`),
  proven in the pageindex-rag Open WebUI pipe. If upstream changes its
  API, only the adapter changes.

## Status visibility

- `GET /status` lists every document with indexing state, page count, and
  build time. `GET /status/<paperless_id>` for one document.
- `POST /chat` streams newline-delimited JSON events:
  `{"type":"status","text":"Searching document sections..."}`,
  then `{"type":"answer","text":"..."}`, then
  `{"type":"references","references":[{"id":1,"title":"...","pages":[12]}]}`.
  If a document is still indexing, the status event says so with progress
  instead of hanging.
- The Paperless patch forwards status events as streamed chat text, so the
  user sees the engine working, with elapsed time.

## Why

Baseline test (2026-12-11, Roche cobas HCV 6800 IFU, 10 hard questions,
MiniCPM5-2B): native Paperless chat scored 5 correct, 1 partial, 3 wrong,
1 timeout. Table values (on-board stability 40 h / 8 h) were refused as
"not in the document", a retrieval failure. PageIndex section navigation
targets exactly that class, and adds page citations native chat lacks.
Reasoning failures of a 2B model are out of scope for retrieval; the eval
gate is beating the baseline on the same 10 questions.

## Run

```bash
# From docker/pageindex with PAPERLESS_SECRET_KEY and
# PAPERLESS_ADMIN_PASSWORD set in .env. Default llama service requires NVIDIA.
docker compose up -d --build
docker compose exec pageindex python -c 'import httpx; print(httpx.get("http://localhost:8899/status").json())'
```

### Optional PaddleOCR for handwritten scans

From `docker/pageindex`, use the existing Paperless build with the OCR overlay.
This keeps the PageIndex chat engine and mounts the OCRmyPDF plugin read-only.
The build host needs curl and sha256sum or shasum. Model downloads are pinned
and verified. The CPU worker has no published port.

```sh
sh ../paddleocr/fetch-models.sh
docker compose -f compose.yaml -f paddleocr.yaml up -d --build --wait
```

If you already use an override, include it explicitly before `-f paddleocr.yaml`
on every Compose command. Check the merged settings with `docker compose config`
locally, especially if you already set `PAPERLESS_OCR_USER_ARGS`. Keep secrets private.
To disable the plugin, omit the PaddleOCR overlay and recreate the webserver.
Stop the unused worker separately. Existing documents are not reprocessed.

Paperless keeps the original and creates a searchable PDF when OCR runs.
The PageIndex sidecar downloads the archive by default. To smoke test, upload
[Microsoft's handwritten whiteboard photo](https://github.com/Azure-Samples/cognitive-services-sample-data-files/blob/65af3b93cab5f45c76594f3265210646d4b3809e/ComputerVision/Images/handwritten_text.jpg)
through Paperless, search for `change`, and ask the document chat for the
first line with its page. Check the transcription against the photo, including
word boundaries. See the [worker details](../paddleocr/README.md).

Keep the sidecar on a trusted internal network. It relies on Paperless for
authorization. Never publish its API directly. The standalone stack logs in
with the configured trial account. For an existing stack, use the example
override from the repository root with a scoped API token.

Environment:

| Variable | Default | Meaning |
|---|---|---|
| `PAPERLESS_URL` | `http://webserver:8000` | Paperless base URL |
| `PAPERLESS_TOKEN` | or username/password | Paperless API token |
| `LLAMA_BASE_URL` | `http://llama:8080/v1` | OpenAI-compatible LLM endpoint |
| `PAGEINDEX_STORE` | `/data` | Trees + registry volume |
| `POLL_SECONDS` | `30` | Paperless poll interval |
| `PORT` | `8899` | Sidecar HTTP port |

## Evidence and indexing

Click a source title for the first cited page or select an individual page.
Local PageIndex supplies page references. Boxes are conservative text matches
for short quotes and values on the cited page. Ambiguous matches leave a
page link only. A match alone does not establish that a claim is correct.
Page-only citations without a document name are accepted for one source only.

The first poll rebuilds older registry entries without a modification timestamp.
After a change, the sidecar downloads the PDF and compares its SHA-256 digest
before rebuilding. Interrupted jobs restart on the next poll. Removing a
document from Paperless removes it from the active registry on the next full
poll. Old PDF copies and superseded SDK trees may remain on the data volume.
Protect that volume as you would the document library.

Run offline regression tests from this directory in a virtual environment.

```bash
python -m pip install -r requirements.txt pytest
python -m pytest -c /dev/null -q test_sidecar.py
```

The ten-question comparison above still requires a live model run.

## Reading mode

On screens at least 992 pixels wide, the current version of a PDF opens in
reading mode when AI is enabled, including on Content and Metadata links.
Edit details reveals the selected tab for this visit. Opening another document
or reloading returns to the reader. Use Edit details to reach metadata, version
controls and actions. Reading mode uses the internal PDF viewer to draw
citations even if you prefer a native viewer when editing.

Drag the divider or focus it and use the arrow keys to adjust chat width.
Hide chat keeps the current conversation running. The browser remembers
chat width and visibility.

The reader keeps up to 60 messages per document for the 20 most recently
updated conversations. Questions, completed answers and page references
are saved in browser session storage for this account and tab. Refreshing
restores them. Clear chat removes the current conversation. Each conversation
expires after 24 hours without a new message. Signing out through the user
menu clears all reader conversations in this tab. History does not sync to
other devices. Closing the tab normally ends the session, though browsers
can restore sessions. On shared devices, clear chats before leaving.

Reloading, switching documents or leaving reading mode stops a streaming
answer. Earlier messages are for display only and are not sent as context
with subsequent questions.

### Chat readiness

The expanded upload tray distinguishes successful import from indexing.
The PDF reader checks the authorized document at
`GET /api/documents/chat/?document_id=ID` every ten seconds while pending.
It enables chat after the index matches the current document revision.
Elapsed time and page count describe the job, not a completion estimate.
Readiness confirms the index exists. A working inference server is still
required, and the index can only include text available in the source PDF.

The root stack sets `PAGEINDEX_SUMMARY_CONCURRENCY=1` to limit outstanding
model requests to one per indexing stage (summaries and expansion can
overlap). This reduces queueing on a shared single-slot server. An active
inference can still delay chat. The NVIDIA stack keeps the SDK defaults.
