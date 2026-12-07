# Offline check of bench/mt/judge.py with the real anthropic SDK and only its HTTP layer faked: what a request
# carries (model, refusal fallbacks, effort, schema, cached rubric, never a runner's error text), that each score
# lands on the runner behind its shuffled letter, and how refusals, cut-off answers, answers that don't match the
# request and API errors are handled. No network, no API key, no cost. Needs: pip install anthropic==2.12.0
# usage: python bench/test_judge.py
import contextlib, importlib.util, io, json, os, tempfile

# Nothing here may reach real credentials, even with the key check broken: no key, no config folders.
TMP = tempfile.TemporaryDirectory()
for k in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME"):
    os.environ[k] = TMP.name
for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL"):
    os.environ.pop(k, None)

import anthropic, httpx2

path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mt", "judge.py")
spec = importlib.util.spec_from_file_location("judge", path)
judge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(judge)


def run(fn):
    """("returned", value), ("exit", code) or ("raised", exception): a crash becomes an assertion, not a traceback."""
    try:
        with contextlib.redirect_stdout(io.StringIO()) as out:
            r = ("returned", fn())
    except SystemExit as e:
        r = ("exit", e.code)
    except Exception as e:
        r = ("raised", e)
    run.out = out.getvalue()
    return r


class Server:
    """Fake API: each reply is a function of the request body, or an exception raised by the transport."""

    def __init__(self, *replies):
        self.replies, self.bodies, self.betas = list(replies), [], []

    def __call__(self, request):
        self.bodies.append(json.loads(request.content))
        self.betas.append(request.headers.get("anthropic-beta", ""))
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r(self.bodies[-1])

    def kw(self):
        return dict(max_retries=0, http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(self)))


def sse(events):
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()


def reply(blocks, stop="end_turn", model="claude-opus-5-5", iterations=None, stop_details=None, cache=(0, 0)):
    """One streamed message. blocks: a function of the request body giving content blocks; text blocks stream."""
    def make(body):
        usage = {"input_tokens": 9, "output_tokens": 1, "cache_read_input_tokens": cache[0],
                 "cache_creation_input_tokens": cache[1]}
        ev = [{"type": "message_start", "message": {"id": "msg_1", "type": "message", "role": "assistant",
                                                    "model": model, "content": [], "stop_reason": None,
                                                    "stop_sequence": None, "usage": usage}}]
        for i, b in enumerate(blocks(body)):
            if b["type"] == "text":
                ev += [{"type": "content_block_start", "index": i, "content_block": {"type": "text", "text": ""}},
                       {"type": "content_block_delta", "index": i, "delta": {"type": "text_delta", "text": b["text"]}}]
            else:
                ev.append({"type": "content_block_start", "index": i, "content_block": b})
            ev.append({"type": "content_block_stop", "index": i})
        end = dict(usage, output_tokens=5, **({"iterations": iterations} if iterations else {}))
        ev += [{"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None,
                                                   "stop_details": stop_details}, "usage": end},
               {"type": "message_stop"}]
        return httpx2.Response(200, headers={"content-type": "text/event-stream"}, content=sse(ev))
    return make


SCORE = {"Morning": 70, "Good morning": 100, "こんにちは": 95, "Bye": 60, "Goodbye": 99}


def grade(tweak=lambda items: items):
    """Blocks of a correct answer (a thinking block, then the JSON), scoring each candidate by its text."""
    def blocks(body):
        items = json.loads(body["messages"][0]["content"])
        out = [{"id": it["id"], "scores": [{"label": L, "note": "fine", "score": SCORE[t]}
                                           for L, t in it["candidates"].items()]} for it in items]
        return [{"type": "thinking", "thinking": "hm", "signature": "s"},
                {"type": "text", "text": json.dumps({"items": tweak(out)}, ensure_ascii=False)}]
    return blocks


def rows():
    return [{"set": "stream", "ja": "おはよう", "ref": "Good morning", "fastmt": "Morning", "fastmt_ms": 5,
             "bigmt": "Good morning", "bigmt_ms": 9},
            {"set": "fleurs", "text": "Hello there", "src": "eng_Latn", "ref": "こんにちは",
             "fastmt": "<error out of memory in C:\\Users\\someone\\model>", "fastmt_ms": 1,
             "bigmt": "こんにちは", "bigmt_ms": 8},
            {"set": "stream", "ja": "さようなら", "ref": "Goodbye", "fastmt": "Bye", "fastmt_ms": 4,
             "bigmt": "Goodbye", "bigmt_ms": 7}]


def scores(rs):
    return [(r.get("fastmt_judge"), r.get("bigmt_judge")) for r in rs]


NONE = [(None, None)] * 3
judge.CHUNK = 2  # rows 0-1 in the first request, row 2 in the second
T = TMP.name
RES = os.path.join(T, "res.json")
with open(RES, "w", encoding="utf-8") as f:
    json.dump(rows(), f, ensure_ascii=False)

# The rubric is long enough to be cached (Opus 5.5 caches prompts of 512 tokens or more).
assert len(judge.RUBRIC) >= 3000, len(judge.RUBRIC)

# No argument: a usage line, not a traceback.
r = run(lambda: judge.main([]))
assert r[0] == "exit" and "usage" in str(r[1]), r

# No key: a clear message naming the variable, and nothing sent.
s = Server()
r = run(lambda: judge.main([RES], **s.kw()))
assert r[0] == "exit" and "ANTHROPIC_API_KEY is not set" in str(r[1]), r
assert s.bodies == [], "a request went out without a key"

os.environ["ANTHROPIC_API_KEY"] = "test-key"  # a fake; every request below goes to the fake server

# Good run: what is sent, and each score lands on the runner behind its letter.
s = Server(reply(grade(), cache=(0, 900)), reply(grade(), cache=(900, 0)))
rs = rows()
r = run(lambda: judge.judge(rs, judge.make_client(**s.kw())))
assert r[0] == "returned", r
st = r[1]
for body, beta in zip(s.bodies, s.betas):
    assert body["model"] == "claude-opus-5-5" and body["max_tokens"] == 64000 and body["stream"] is True, body
    assert body.get("fallbacks") == "default" and "server-side-fallback-2026-07-01" in beta, (body, beta)
    assert body["output_config"].get("effort") == "high", body["output_config"]
    assert body["output_config"]["format"] == {"type": "json_schema", "schema": judge.SCHEMA}, body["output_config"]
    assert body["system"] == [{"type": "text", "text": judge.RUBRIC, "cache_control": {"type": "ephemeral"}}], body
sent = "".join(b["messages"][0]["content"] for b in s.bodies)
assert "<error" not in sent and "someone" not in sent, ("a runner's error text was sent", sent)
assert "fastmt" not in sent and "bigmt" not in sent and "fleurs" not in sent, "more than the sentences was sent"
first = json.loads(s.bodies[0]["messages"][0]["content"])
assert [len(it["candidates"]) for it in first] == [2, 1], first  # the error drops one candidate, not the sentence
assert set(first[1]) == {"id", "source", "reference", "candidates"} and first[1]["source"] == "Hello there", first
assert scores(rs) == [(70, 100), (None, 95), (60, 99)], scores(rs)
assert rs[0]["bigmt_judge_note"] == "fine", rs[0]
assert st["chunks"] == 2 and st["cache_read"] == 900 and st["cache_write"] == 900 and st["stopped"] is None, st
assert st["fallback"] == 0 and st["models"] == {"claude-opus-5-5"}, st

# A row with no reference (sentences.json's reazon set has none): sent without one, and still scored.
s = Server(reply(grade()))
rs = [{k: v for k, v in rows()[0].items() if k != "ref"}]
r = run(lambda: judge.judge(rs, judge.make_client(**s.kw())))
assert r[0] == "returned", r
item = json.loads(s.bodies[0]["messages"][0]["content"])[0]
assert set(item) == {"id", "source", "candidates"} and item["source"] == "おはよう", item
assert scores(rs) == [(70, 100)], scores(rs)

# A fallback mid-answer: the declined model's partial text comes before the fallback block and is not parsed.
def midway(body):
    return [{"type": "text", "text": '{"items": [{"id": 0, "sc'},
            {"type": "fallback", "from": {"model": "claude-opus-5-5"}, "to": {"model": "claude-opus-5"}}
            ] + grade()(body)[1:]
s = Server(reply(midway, model="claude-opus-5", iterations=[{"type": "message", "input_tokens": 1, "output_tokens": 1},
                                                              {"type": "fallback_message", "input_tokens": 1,
                                                               "output_tokens": 1}]), reply(grade()))
rs = rows()
r = run(lambda: judge.judge(rs, judge.make_client(**s.kw())))
assert r[0] == "returned" and scores(rs) == [(70, 100), (None, 95), (60, 99)], (r, scores(rs), run.out)
assert r[1]["fallback"] == 1 and r[1]["models"] == {"claude-opus-5", "claude-opus-5-5"}, r[1]

# Each answer below parses as JSON; only its stop reason or its contents may keep it from being used.
CASES = [
    ("refusal", reply(grade(), stop="refusal", stop_details={"type": "refusal", "category": "cyber",
                                                              "explanation": "x"}), "refused", ["cyber"]),
    ("max_tokens", reply(grade(), stop="max_tokens"), "truncated", 1),
    ("a missing sentence", reply(grade(lambda items: items[:1])), "bad", 1),
    ("a missing letter", reply(grade(lambda items: [dict(it, scores=it["scores"][:1]) for it in items])), "bad", 1),
    ("a score of 101", reply(grade(lambda items: [dict(it, scores=[dict(x, score=101) for x in it["scores"]])
                                                    for it in items])), "bad", 1),
]
for what, first_reply, key, want in CASES:
    s = Server(first_reply, reply(grade()))
    rs = rows()
    r = run(lambda: judge.judge(rs, judge.make_client(**s.kw())))
    assert r[0] == "returned", (what, r)
    assert scores(rs)[:2] == NONE[:2] and scores(rs)[2] == (60, 99), (what, "first request's scores used", scores(rs))
    assert r[1][key] == want and r[1]["stopped"] is None, (what, r[1])

# API errors stop the run; what was scored before is kept, and the reason is given.
def mid_error(body):
    return httpx2.Response(200, headers={"content-type": "text/event-stream"},
                           content=sse([{"type": "error", "error": {"type": "overloaded_error", "message": "busy"}}]))


ERRORS = [
    ("401", lambda body: httpx2.Response(401, json={"type": "error", "error": {"type": "authentication_error",
                                                                               "message": "bad key"}}),
     "AuthenticationError", "Check ANTHROPIC_API_KEY"),
    ("529", lambda body: httpx2.Response(529, json={"type": "error", "error": {"type": "overloaded_error",
                                                                               "message": "busy"}}),
     "OverloadedError", ""),
    ("no connection", httpx2.ConnectError("down"), "APIConnectionError", ""),
    ("error mid-stream", mid_error, "APIStatusError", ""),
]
for what, err, name, hint in ERRORS:
    s = Server(reply(grade()), err)
    with open(RES, "w", encoding="utf-8") as f:
        json.dump(rows(), f, ensure_ascii=False)
    r = run(lambda: judge.main([RES], **s.kw()))
    assert r == ("returned", 1), (what, "a failed run must stop with exit code 1", r)
    with open(os.path.join(T, "res-judged.json"), encoding="utf-8") as f:
        done = json.load(f)
    assert scores(done) == [(70, 100), (None, 95), (None, None)], (what, scores(done))
    assert f"stopped early, partial results kept: {name}" in run.out and hint in run.out, (what, run.out)
    assert "refusal fallbacks are on" in run.out, (what, run.out)
print("OK")
