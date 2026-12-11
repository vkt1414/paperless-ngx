#!/usr/bin/env python3
"""Upload cobas HCV IFU to local Paperless, wait for AI index, ask 10 hard questions."""
import json, os, sys, time, urllib.request, urllib.error, uuid, mimetypes

BASE = "http://127.0.0.1:8879"
IFU_URL = "https://assets.roche.com/f/173850/x/db8fd9d72e/09040765190-cobas-hcv-en.pdf"
IFU_FILE = "cobas-hcv-6800-ifu.pdf"

def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)

def req(method, path, token=None, data=None, headers=None, timeout=60):
    h = dict(headers or {})
    if token:
        h["Authorization"] = f"Token {token}"
    r = urllib.request.Request(BASE + path, data=data, headers=h, method=method)
    with urllib.request.urlopen(r, timeout=timeout) as resp:
        return resp.status, resp.read()

def wait_up():
    for i in range(120):
        try:
            s, _ = req("GET", "/api/", timeout=10)
            log("paperless up", s); return
        except Exception as e:
            if i % 6 == 0: log("waiting for paperless...", e)
            time.sleep(10)
    sys.exit("paperless did not come up")

def get_token(password):
    data = json.dumps({"username": "trial-admin", "password": password}).encode()
    s, body = req("POST", "/api/token/", data=data, headers={"Content-Type": "application/json"})
    return json.loads(body)["token"]

def download_ifu():
    if os.path.exists(IFU_FILE) and os.path.getsize(IFU_FILE) > 1000000:
        log("ifu present", os.path.getsize(IFU_FILE)); return
    log("downloading ifu")
    urllib.request.urlretrieve(IFU_URL, IFU_FILE)
    log("ifu downloaded", os.path.getsize(IFU_FILE))

def upload(token):
    # check existing
    s, body = req("GET", "/api/documents/?title__icontains=cobas", token=token)
    results = json.loads(body).get("results", [])
    if results:
        log("document already exists id", results[0]["id"]); return results[0]["id"]
    boundary = uuid.uuid4().hex
    with open(IFU_FILE, "rb") as f:
        content = f.read()
    parts = []
    parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"title\"\r\n\r\ncobas HCV 6800 IFU\r\n".encode())
    parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"document\"; filename=\"{IFU_FILE}\"\r\nContent-Type: application/pdf\r\n\r\n".encode() + content + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    data = b"".join(parts)
    s, body = req("POST", "/api/documents/post_document/", token=token, data=data,
                  headers={"Content-Type": f"multipart/form-data; boundary={boundary}"}, timeout=120)
    log("upload response", s, body[:200])
    task_id = json.loads(body)
    if isinstance(task_id, str):
        for i in range(90):
            time.sleep(10)
            try:
                s, body = req("GET", f"/api/tasks/?task_id={task_id}", token=token)
                parsed = json.loads(body)
                tasks = parsed.get("results", parsed) if isinstance(parsed, dict) else parsed
                if tasks and tasks[0].get("status") == "SUCCESS":
                    doc_id = tasks[0].get("related_document")
                    log("ingested document id", doc_id); return doc_id
                if tasks and tasks[0].get("status") == "FAILURE":
                    sys.exit(f"ingest failed: {tasks[0]}")
                if i % 6 == 0: log("ingesting...", tasks[0].get("status") if tasks else "?")
            except Exception as e:
                log("task poll error", e)
    # fallback search
    s, body = req("GET", "/api/documents/?title__icontains=cobas", token=token)
    results = json.loads(body).get("results", [])
    if results: return results[0]["id"]
    sys.exit("document not found after upload")

def chat(token, q, doc_id=None):
    payload = {"q": q}
    if doc_id: payload["document_id"] = doc_id
    data = json.dumps(payload).encode()
    t0 = time.time()
    s, body = req("POST", "/api/documents/chat/", token=token, data=data,
                  headers={"Content-Type": "application/json"}, timeout=600)
    return body.decode(errors="replace"), round(time.time() - t0, 1)

def main():
    password = os.environ["PAPERLESS_ADMIN_PASSWORD"]
    wait_up()
    token = get_token(password)
    log("token ok")
    download_ifu()
    doc_id = upload(token)
    # wait for AI index: probe chat until it answers from content
    for i in range(60):
        try:
            ans, dt = chat(token, "What assay is this document about?", doc_id)
            log("probe", dt, ans[:160].replace("\n", " "))
            if "couldn't find" not in ans and "something went wrong" not in ans:
                break
        except Exception as e:
            log("probe error", e)
        time.sleep(20)
    questions = json.load(open("questions.json"))
    results = []
    for i, item in enumerate(questions, 1):
        log(f"Q{i}: {item['q']}")
        try:
            ans, dt = chat(token, item["q"], doc_id)
        except Exception as e:
            ans, dt = f"ERROR: {e}", -1
        log(f"A{i} ({dt}s):", ans[:400].replace("\n", " "))
        results.append({"n": i, "q": item["q"], "gt": item["gt"], "answer": ans, "seconds": dt})
        json.dump(results, open("results.json", "w"), indent=2)
    with open("results.md", "w") as f:
        f.write("# Paperless chat hard-question results: cobas HCV IFU\n\n")
        for r in results:
            f.write(f"## Q{r['n']}. {r['q']}\n\nGround truth: {r['gt']}\n\nAnswer ({r['seconds']}s):\n\n{r['answer']}\n\n")
    log("DONE results.md written")

if __name__ == "__main__":
    main()
