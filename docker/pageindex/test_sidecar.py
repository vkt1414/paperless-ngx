"""Offline tests using real PDFs and PageIndex's local citation parser."""
from io import BytesIO
from unittest.mock import Mock

import httpx
import pymupdf
import pytest
from pageindex import PageIndexClient

import sidecar as app


@pytest.fixture
def library(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "STORE", tmp_path)
    monkeypatch.setattr(app, "REGISTRY_PATH", tmp_path / "registry.json")
    monkeypatch.setattr(app, "_registry", {})
    (tmp_path / "pdfs").mkdir()
    for pid in ("1", "2"):
        with pymupdf.open() as pdf:
            for rotation in (0, 90):
                page = pdf.new_page()
                page.insert_text((70, 100), "Storage conditions: 48 h and 8 h and 40 h and 40 h")
                page.set_rotation(rotation)
            pdf.save(tmp_path / "pdfs" / f"{pid}.pdf")
        app._registry[pid] = dict(title=f"Doc {pid}", state="ready",
                                  pageindex_doc_id=f"pi-{pid}", page_count=2)
    return app._registry


@pytest.fixture
def client():
    sdk = object.__new__(PageIndexClient)
    sdk.get_document = lambda key: {"name": key[3:] + ".pdf"}
    return sdk


def test_sources(client, library):
    text, refs = app.resolve_answer(
        client, '8 h <cite doc="1.pdf" page="2"/>. 40 h <doc=2.pdf;page=1>.', library)
    assert text == "8 h. 40 h."
    assert [(r["id"], r["pages"]) for r in refs] == [(1, [2]), (2, [1])]
    box, = refs[0]["highlights"]
    assert box["text"] == "8 h" and box["page"] == 2
    assert 0.8 < box["box"][0] < box["box"][2] <= 1
    assert refs[1]["highlights"] == []  # repeated value


@pytest.mark.parametrize("tag", [
    "(page 1)", '<cite doc="3.pdf" page="1"/>', '<cite doc="1.pdf" page="3"/>',
    '<cite page="1"/>', "uncited",
])
def test_no_misattribution(client, library, tag):
    assert not app.resolve_answer(client, "8 h " + tag, library)[1]


def test_single_document(client, library):
    _, refs = app.resolve_answer(client, "8 h (page 1)", {"2": library["2"]})
    assert refs[0]["id"] == 2 and refs[0]["pages"] == [1]


@pytest.mark.parametrize("payload", [{}, {"document_ids": []}, {"document_ids": [True]}])
def test_empty_scope(library, payload):
    handler = object.__new__(app.Handler)
    body = app.json.dumps(payload).encode()
    handler.path = "/chat"
    handler.headers = {"Content-Length": len(body)}
    handler.rfile = BytesIO(body)
    handler._json = Mock()
    handler.do_POST()
    assert handler._json.call_args.args[1] == 400


def test_refresh(library, monkeypatch):
    library["1"]["state"] = "indexing"
    library["2"]["modified"] = "old"
    library["3"] = {"state": "ready"}
    def request(req):
        if req.url.path.endswith("download/"):
            pid = req.url.path.split("/")[-3]
            return httpx.Response(200, content=(app.STORE / "pdfs" / f"{pid}.pdf").read_bytes())
        page = int(req.url.params["page"])
        return httpx.Response(200, json={
            "next": "more" if page == 1 else None,
            "results": [{"id": page, "modified": "new", "title": str(page)}],
        })

    monkeypatch.setattr(app, "_paperless", lambda: httpx.Client(
        transport=httpx.MockTransport(request), base_url="http://test"))
    build = Mock(side_effect=["a", "b"])
    monkeypatch.setattr(app, "build_tree", build)
    app.poll_once()
    assert set(library) == {"1", "2"}
    assert [e["pageindex_doc_id"] for e in library.values()] == ["a", "b"]
    library["1"]["modified"] = "older"
    app.poll_once()
    assert build.call_count == 2
    assert all(e["state"] == "ready" for e in library.values())


def test_quoted_phrase(client, library):
    _, refs = app.resolve_answer(client, '"Storage conditions" (page 1)', {"1": library["1"]})
    assert refs[0]["highlights"][0]["text"] == "Storage conditions"


def test_chat_stream(client, library, monkeypatch):
    client.chat = Mock(return_value='8 h <cite doc="1.pdf" page="1"/>')
    monkeypatch.setattr(app, "_client", lambda: client)
    handler = object.__new__(app.Handler)
    body = app.json.dumps({"q": "Duration?", "document_ids": [1]}).encode()
    handler.path = "/chat"
    handler.headers = {"Content-Length": len(body)}
    handler.rfile = BytesIO(body)
    handler.wfile = BytesIO()
    handler.send_response = handler.send_header = handler.end_headers = Mock()
    handler.do_POST()
    assert client.chat.call_args.kwargs["doc_id"] == ["pi-1"]
    events = [app.json.loads(line) for line in handler.wfile.getvalue().splitlines()]
    assert events[-2] == {"type": "answer", "text": "8 h"}
    ref, = events[-1]["references"]
    assert ref["id"] == 1 and ref["pages"] == [1]
    assert ref["highlights"][0]["text"] == "8 h"


def test_split_word_and_wrapped_quote(library):
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((70, 100), "Quantitative nucleic acid test\nfor use on the systems")
        pdf.save(app.STORE / "pdfs" / "4.pdf")
    boxes = app.find_boxes(4, [1], '"Quantitative n ucleic acid test for use on the systems"')
    assert len(boxes) == 2
    assert boxes[0]["box"][1] < boxes[1]["box"][1]
    assert "nucleic" in boxes[0]["text"]


def test_numeric_boundaries(library):
    assert not app.find_boxes(1, [1], '"4 8 h and 8 h"')
    assert not app.find_boxes(1, [1], '"8 h and 4 0 h"')


def test_page_13_list_citation(client, library):
    with pymupdf.open() as doc:
        for _ in range(13):
            page = doc.new_page()
        page.insert_text((60, 150), "Annual membership renewal requires written confirmation.")
        page.insert_text((60, 230), "The final section covers regional notices.")
        doc.save(app.STORE / "pdfs" / "5.pdf")
    ready = {"5": dict(title="Policy", pageindex_doc_id="pi-5", page_count=13)}
    answer = ("- **Annual membership** renewal requires written confirmation.\n"
              "- Notices are also discussed. (page 13)")
    _, refs = app.resolve_answer(client, answer, ready)
    box, = refs[0]["highlights"]
    assert box["page"] == 13 and box["text"].startswith("Annual membership")
    assert not app.find_boxes(5, [12], answer)


def test_ambiguous_or_paraphrased_prose_is_not_boxed():
    phrase = "Annual membership renewal requires written confirmation"
    words = [(0, 0, 1, 1, token, 0, 0, i) for i, token in enumerate(phrase.split())]
    assert not list(app.prose_spans(words * 2, phrase))
    assert not list(app.prose_spans(words, "A letter is needed for renewal"))
    assert not list(app.prose_spans(words, "Annual membership\nrenewal requires"))


def test_explicit_prose_attribution(client, library):
    answer = "These details are from **page 2** of the document."
    ready = {"1": library["1"]}
    text, refs = app.resolve_answer(client, answer, ready)
    assert text == answer
    assert refs[0]["pages"] == [2]
    assert not app.resolve_answer(client, answer, library)[1]
    for invalid in ("See page 2.", "From page 3 of this file.", "Page 1. " + answer):
        assert not app.resolve_answer(client, invalid, ready)[1]


def test_pageindex_box_precedes_local_matching(client, library):
    tag = '<cite doc="1.pdf" page="1" box="0.1,0.2,0.7,0.4"/>'
    _, refs = app.resolve_answer(client, "8 h " + tag, library)
    assert refs[0]["highlights"] == [{"page": 1, "box": [0.1, 0.2, 0.7, 0.4]}]
    client.get_citations = Mock(return_value=[
        {"doc_id": "pi-1", "page": 1, "box": [0, 0, 2, 1]},
    ])
    _, refs = app.resolve_answer(client, "8 h " + tag, library)
    assert refs[0]["highlights"][0]["text"] == "8 h"


def test_skip_incidental_heading_and_note(client, library):
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((40, 60), "Annual membership renewal policy", fontsize=18)
        page.insert_text((40, 100), "Note:", fontname="hebo")
        page.insert_text((100, 100), "Always keep your contact details current.")
        page.insert_text((40, 160), "Renewal requires written confirmation from members.")
        pdf.save(app.STORE / "pdfs" / "7.pdf")
    ready = {"7": dict(title="Policy", pageindex_doc_id="pi-7", page_count=1)}
    answer = "Annual membership renewal policy\nAlways keep your contact details current."
    def highlights(text, question):
        _, refs = app.resolve_answer(client, text + " (page 1)", ready, question=question)
        assert refs[0]["pages"] == [1]
        return [h["text"] for h in refs[0]["highlights"]]
    assert highlights(answer, "How do I renew?") == []
    assert highlights(answer, "What is the heading?") == ["Annual membership renewal policy"]
    assert highlights(answer, "What does the note say?") == ["Always keep your contact details current"]
    assert highlights(answer + "\nRenewal requires written confirmation from members.",
                      "How do I renew?") == ["Renewal requires written confirmation from members"]
