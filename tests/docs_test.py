"""문서 통합 검색과 이미지 표시: 가짜 OpenSearch·모델 서버로 사용자 권한까지 확인합니다. 실행: uv run python tests/docs_test.py"""
import base64, json, os, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IDS = {n: f"{n:016x}-{n:08x}-{n:016x}" for n in (1, 2, 3, 4)}
PNG = b"\x89PNG\r\n\x1a\nfake"
SEEN, STATE = [], {"model": "m", "rerank": True}


def chunk(role, name, text, n, vec):
    return {"ranger_role": role, "doc_name": name, "page": 1, "classification": role, "image_ids": [IDS[n]], "vector": vec,
            "text": f"{text}\n![{name}](/doc-image/docs_main/{IDS[n]})"}


DOCS = {"a": chunk("pub", "벨트.docx", "벨트 쏠림 조치", 1, [1, 0]), "b": chunk("pub", "프레스.docx", "설비 카드", 2, [.9, .1]), "s": chunk("sec", "비밀.docx", "벨트 쏠림 비밀", 3, [1, 0])}
TWO = {"t": {**chunk("pub", "컨베이어.png", "벨트 컨베이어 사진", 4, [.95, .05]), "text": f"벨트 컨베이어 사진\n![c](/doc-image/docs_two/{IDS[4]})"}}
IMGS2 = {IDS[4]: ("pub", [0, .9])}
IMGS = {IDS[1]: ("pub", [1, 0]), IDS[2]: ("pub", [0, 1]), IDS[3]: ("sec", [0, 1])}
ROLES = {"kim": {"pub"}, "lee": {"pub", "sec"}}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def go(self):
        b = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        p, auth = self.path.split("?")[0], self.headers.get("Authorization") or ""
        SEEN.append((p, b, auth, self.headers.get("Cookie")))
        self.out(*self.answer(p, b, auth))
    do_GET = do_POST = go

    def answer(self, p, b, auth):
        if p.startswith("/v1/"):
            if auth != "Bearer mk":
                return 401, {}
            if p.endswith("/rerank"):
                return (200, {"results": [{"index": i, "relevance_score": 1.0 if "프레스" in t else .1} for i, t in enumerate(b["documents"])]}) if STATE["rerank"] else (500, {})
            return 200, {"data": [{"index": 0, "embedding": [0, 1] if "messages" in b else [1, 0]}]}
        tok = (self.headers.get("Cookie") or "").partition("hadoop-jwt=")[2]
        if not tok:
            return 401, {}
        roles = ROLES[json.loads(base64.urlsafe_b64decode(tok.split(".")[1] + "=="))["sub"]]
        if p.startswith("/docs_closed"):
            return 403, {}
        two = p.startswith("/docs_two")
        if p.endswith("/_mapping"):
            return 200, {"docs_main": {"mappings": {"_meta": {"om": {"model": STATE["model"], "input": "none", "image_model": "vl"}}}}}
        if not p.endswith("/_search"):
            return 404, {}
        (k, v), = b["query"].items()
        img, pics = "_images/" in p, IMGS2 if two else IMGS
        if k == "ids":
            i = v["values"][0]
            ok = i in pics and pics[i][0] in roles
            return 200, {"hits": {"hits": [{"_id": i, "_source": {"mime": "image/png", "data": base64.b64encode(PNG).decode()}}] if ok else []}}
        if img:
            q = v["image_vector"]["vector"]
            rows = sorted(((sum(x * y for x, y in zip(q, e)), i) for i, (r, e) in pics.items() if r in roles), reverse=True)
            return 200, {"hits": {"hits": [{"_id": i, "_score": v} for v, i in rows]}}
        rows = {i: d for i, d in (TWO if two else DOCS).items() if d["ranger_role"] in roles}
        score = {}
        if k == "multi_match":
            rows = {i: d for i, d in rows.items() if any(w in d["text"] for w in v["query"].split())}
        elif k == "terms":
            rows = {i: d for i, d in rows.items() if set(d["image_ids"]) & set(v["image_ids"])}
        else:
            q = v["vector"]["vector"]
            assert v["vector"]["k"] == 800
            score = {i: sum(a * c for a, c in zip(q, d["vector"])) for i, d in rows.items()}
            rows = dict(sorted(rows.items(), key=lambda x: -score[x[0]]))
        return 200, {"hits": {"hits": [{"_id": i, "_score": score.get(i, 1), "_source": {a: c for a, c in d.items() if a != "vector"}} for i, d in rows.items()]}}

    def out(self, code, d):
        r = json.dumps(d).encode()
        self.send_response(code); self.send_header("Content-Length", str(len(r))); self.end_headers(); self.wfile.write(r)


def jwt(sub):
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")  # noqa: E731
    return f"{enc({'alg': 'none'})}.{enc({'sub': sub, 'exp': int(time.time()) + 3600})}.c2lnbmF0dXJlX3Rlc3Q"


srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
U = f"http://127.0.0.1:{srv.server_port}"
B = "http://127.0.0.1:18093/"
env = dict(os.environ, DATA_DIR=tempfile.mkdtemp(), CDSW_APP_PORT="18093", ADMIN_USERS="kim", OPENSEARCH_URL=U, EMBED_BASE_URL=U + "/v1", EMBED_MODEL="m",
           EMBED_API_KEY="mk", IMAGE_EMBED_MODEL="vl", RERANK_MODEL="", LLM_BASE_URL="http://127.0.0.1:1/v1", LLM_MODEL="x")
app = subprocess.Popen([sys.executable, os.path.join(ROOT, "app.py")], env=env)
try:
    for _ in range(100):
        try:
            requests.get(B + "brand-logo.svg", timeout=1); break
        except requests.RequestException:
            time.sleep(.2)
    hk = {"Remote-User": "kim"}
    for u in ("kim", "lee"):
        requests.post(B + "api/knox", headers={"Remote-User": u}, json={"label": u, "token": jwt(u)}).raise_for_status()

    def search(**args):
        r = requests.post(B + "api/admin/test/tool", headers=hk, json={"server": "cdp", "tool": "opensearch_document_search", "args": args}).json()
        return json.loads(r["raw"])
    d = search(query_text="벨트 쏠림")
    assert [h["doc_name"] for h in d["hits"]] == ["벨트.docx", "프레스.docx"] and d["hits"][0]["ranks"] == {"키워드": 1, "텍스트 벡터": 1} and not d["notes"], d
    d = search(query_text="기름 샌 설비", find_images=True)
    assert d["hits"][0]["doc_name"] == "프레스.docx" and d["hits"][0]["ranks"]["이미지 벡터"] == 1 and "비밀" not in json.dumps(d, ensure_ascii=False), d
    assert "docs_ 로 시작" in search(query_text="x", index="other")["error"]
    # 인덱스 여러 개: 순위를 합치고, 권한이 없는 인덱스는 건너뛴다
    s = requests.get(B + "api/admin/settings", headers=hk).json()["services"]
    requests.put(B + "api/admin/settings/services", headers=hk, json={**s, "docs_index": "docs_main, docs_two,docs_closed"}).raise_for_status()
    d = search(query_text="벨트 쏠림")
    assert [(h["index"], h["doc_name"]) for h in d["hits"]] == [("docs_main", "벨트.docx"), ("docs_two", "컨베이어.png"), ("docs_main", "프레스.docx")], d
    assert len(d["notes"]) == 1 and "docs_closed" in d["notes"][0] and d["hits"][1]["ranks"] == {"키워드": 1, "텍스트 벡터": 2}, d
    d = search(query_text="컨베이어 사진", find_images=True)
    assert {h["doc_name"]: h["ranks"].get("이미지 벡터") for h in d["hits"]} == {"프레스.docx": 1, "컨베이어.png": 2, "벨트.docx": 3}, d
    assert "/doc-image/docs_two/" in next(h["text"] for h in d["hits"] if h["index"] == "docs_two")
    assert {h["index"] for h in search(query_text="벨트", index="docs_two")["hits"]} == {"docs_two"}
    assert "권한 없음" in search(query_text="벨트", index="docs_closed")["error"]
    r = requests.get(B + f"doc-image/docs_two/{IDS[4]}", headers=hk)
    assert r.status_code == 200 and r.content == PNG
    requests.put(B + "api/admin/settings/services", headers=hk, json={**s, "docs_index": "docs_main"}).raise_for_status()
    # 리랭커, 실패했을 때, 모델이 다를 때
    s = requests.get(B + "api/admin/settings", headers=hk).json()["services"]
    assert s["embed_api_key"] == "••••••••", s
    requests.put(B + "api/admin/settings/services", headers=hk, json={**s, "rerank_model": "rr"}).raise_for_status()
    assert search(query_text="벨트 쏠림")["hits"][0]["doc_name"] == "프레스.docx"
    STATE["rerank"] = False
    d = search(query_text="벨트 쏠림")
    assert d["hits"][0]["doc_name"] == "벨트.docx" and "리랭커" in d["notes"][0], d
    STATE["model"] = "other"
    d = search(query_text="벨트 쏠림")
    assert "달라" in d["notes"][0] and "텍스트 벡터" not in d["hits"][0]["ranks"], d
    # 이미지는 보는 사람의 권한으로
    img = lambda u, n: requests.get(B + f"doc-image/docs_main/{IDS[n]}", headers={"Remote-User": u})  # noqa: E731
    r = img("kim", 1)
    assert r.status_code == 200 and r.content == PNG and r.headers["Cache-Control"] == "no-store"
    assert img("kim", 3).status_code == 404 and img("lee", 3).status_code == 200 and img("nobody", 1).status_code == 404
    assert requests.get(B + "doc-image/docs_main/x", headers=hk).status_code == 404
    # Knox 토큰은 모델 서버로, 모델 키는 OpenSearch 로 가지 않는다
    assert all(not c for p, _, _, c in SEEN if p.startswith("/v1/")) and all("mk" not in a for p, _, a, _ in SEEN if not p.startswith("/v1/"))
    print("OK - 문서 검색 테스트 통과")
finally:
    app.terminate()
