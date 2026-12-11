# PageIndex chat for Paperless-ngx (sidecar)

Opt-in PageIndex chat engine for Paperless-ngx. Design goals, in order:

1. **Seamless UX.** Same top-right chat in the Paperless UI. No second app,
   no second login, nothing new to learn.
2. **Maintainable against both upstreams.** Paperless stays a stock image;
   PageIndex is a pinned pip dependency. Updates on either side should be
   a version bump plus the eval, not a merge fight.
3. **Visible status.** Indexing progress and "working on a response" state
   are always shown, never a silent hang.
4. **All local.** Documents, trees, and LLM calls stay on your hardware.
   The LLM is any OpenAI-compatible endpoint (llama.cpp tested with
   MiniCPM5-2B).

## Architecture

```
Paperless UI --chat--> Paperless (stock image + tiny routing patch)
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
  Sidecar unreachable means fall back to native chat. The caller already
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
  user sees the engine working, with real section names when available.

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
cp compose.override.example.yaml compose.override.yaml  # adjust env
docker compose up -d pageindex
curl localhost:8899/health
curl localhost:8899/status
```

Environment:

| Variable | Default | Meaning |
|---|---|---|
| `PAPERLESS_URL` | `http://webserver:8000` | Paperless base URL |
| `PAPERLESS_TOKEN` | (required) | Paperless API token |
| `LLAMA_BASE_URL` | `http://llama:8080/v1` | OpenAI-compatible LLM endpoint |
| `PAGEINDEX_STORE` | `/data` | Trees + registry volume |
| `POLL_SECONDS` | `30` | Paperless poll interval |
| `PORT` | `8899` | Sidecar HTTP port |

## Status of this branch

Step 1 (this commit): sidecar skeleton with polling, tree building, status,
and streaming chat, plus spec. Step 2: eval the sidecar standalone on the
same 10 HCV questions. Step 3, only if it beats baseline: the Paperless
routing patch behind `PAPERLESS_AI_CHAT_ENGINE`, with tests.
