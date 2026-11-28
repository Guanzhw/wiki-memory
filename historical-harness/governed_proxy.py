"""Loopback-only, paid-route-fixed Responses relay for the isolated Codex evaluation."""

import argparse
import contextlib
import gzip
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import sqlite3
import ssl
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx

from codex_surface import filter_request_tools, validate_output_item

MODEL = "gpt-6-luna"
RESPONSES = "https://api.openai.com/v1/responses"
COUNT = RESPONSES + "/input_tokens"
MODEL_MAX_OUTPUT = 128000
COUNT_FIELDS = {"input", "instructions", "model", "parallel_tool_calls", "personality", "reasoning",
                "text", "tool_choice", "tools", "truncation"}
OTHER_FIELDS = {"stream", "stream_options", "store", "service_tier", "include", "prompt_cache_key",
                "metadata", "max_output_tokens", "temperature", "top_p", "client_metadata"}
PATH_RE = re.compile(r"/stage/([a-fA-F0-9-]{32,36})/(none|raw|wiki)/(ingest|solve)/v1/(responses|receipts)")
COUNTER_MESSAGE = "official count"
REQUEST_FIELDS = ("call_id", "started", "sent_at", "ended", "status", "actual_model", "response_id",
                  "upstream_request_id", "input_tokens", "output_tokens", "cached_tokens",
                  "reasoning_tokens", "upper_nanodollars", "reserved_nanos", "error")
SCHEMA = """
CREATE TABLE IF NOT EXISTS proxy_calls(
 call_id TEXT PRIMARY KEY, stage TEXT NOT NULL, arm TEXT NOT NULL, phase TEXT NOT NULL,
 sha TEXT NOT NULL, started REAL NOT NULL, sent_at REAL, ended REAL,
 status TEXT NOT NULL, actual_model TEXT, response_id TEXT, upstream_request_id TEXT,
 input_tokens INTEGER, output_tokens INTEGER, cached_tokens INTEGER, reasoning_tokens INTEGER,
 upper_nanodollars INTEGER, reserved_nanos INTEGER, error TEXT,
 UNIQUE(stage, arm, phase, sha))
"""


class Rejected(Exception):
    def __init__(self, status, label):
        self.status, self.label = status, label
        super().__init__(label)


def dumps(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()


def credible_id(value):
    return value if isinstance(value, str) and re.fullmatch(r"[\w.:-]{1,200}", value, re.ASCII) else None


def prepare(original):
    if not isinstance(original, dict) or original.get("model") != MODEL:
        raise ValueError("model")
    data = dict(original)
    # Every physical request here is stateless; the CLI supplies complete prior items.
    for name in ("previous_response_id", "conversation"):
        if data.pop(name, None) is not None:
            raise ValueError("remote conversation state")
    if set(data) - COUNT_FIELDS - OTHER_FIELDS:
        raise ValueError("unrecognized fields " + ",".join(sorted(k for k in set(data) - COUNT_FIELDS - OTHER_FIELDS if credible_id(k))))
    if data.get("store", False) not in (False, None) or data.get("service_tier") not in (None, "default", "auto"):
        raise ValueError("provider tier or persistence")
    if type(data.get("stream", False)) is not bool:
        raise ValueError("stream flag")
    if data.get("include") not in (["reasoning.encrypted_content"], [], None):
        raise ValueError("unsupported response include")
    if data.get("tool_choice", "auto") not in ("auto", "required", "none"):
        raise ValueError("unsupported tool choice")
    if "max_output_tokens" in data and (type(data["max_output_tokens"]) is not int or
                                        not 0 < data["max_output_tokens"] <= MODEL_MAX_OUTPUT):
        raise ValueError("output cap above model limit")
    if isinstance(data.get("input"),list):
        for item in data["input"]:
            if not isinstance(item,dict) or item.get("type") in ("additional_tools", "item_reference"):
                raise ValueError("unrecognized input tool offer")
    data.update(store=False, service_tier="default")
    # The CLI can send local client telemetry; it is unrelated to inference.
    data.pop("client_metadata", None)
    data.pop("metadata", None)
    allowed = filter_request_tools(data)
    return data, allowed


class Journal:
    def __init__(self, path):
        self.path = path
        with self.connection() as db:
            db.execute(SCHEMA)

    @contextlib.contextmanager
    def connection(self):
        with contextlib.closing(sqlite3.connect(self.path, timeout=60)) as db:
            db.row_factory = sqlite3.Row
            with db:
                yield db

    def begin(self, stage, arm, phase, sha):
        call = uuid.uuid4().hex
        try:
            with self.connection() as db:
                db.execute("INSERT INTO proxy_calls(call_id,stage,arm,phase,sha,started,status) "
                           "VALUES(?,?,?,?,?,?,'counting')",(call,stage,arm,phase,sha,time.time()))
        except sqlite3.IntegrityError:
            # The CLI may retry automatically after a disconnect; never re-send the same body for this stage.
            raise Rejected(409, "duplicate stage request; inspect existing receipt")
        return call

    def update(self, call, **fields):
        if set(fields) - set(REQUEST_FIELDS):
            raise ValueError("invalid journal fields")
        with self.connection() as db:
            db.execute("UPDATE proxy_calls SET " + ",".join(k+"=?" for k in fields)
                       + " WHERE call_id=?", (*fields.values(), call))

    def receipts(self, stage, arm, phase):
        with self.connection() as db:
            rows = [dict(r) for r in db.execute("SELECT "+",".join(REQUEST_FIELDS)+
                    " FROM proxy_calls WHERE stage=? AND arm=? AND phase=? ORDER BY started, call_id",
                    (stage,arm,phase))]
        spent = [r for r in rows if r["upper_nanodollars"] is not None]
        totals = {key: sum(r[key] or 0 for r in spent) for key in ("input_tokens","output_tokens",
                  "cached_tokens","reasoning_tokens","upper_nanodollars")}
        return {"stage": stage, "arm": arm, "phase": phase, "receipt_count":len(spent),
                "calls":rows, "receipts":spent, "totals":totals}


def sse_events(raw):
    # Preserve the original bytes for the CLI; parse a separate copy for validation.
    records = raw.decode("utf-8").replace("\r\n","\n").replace("\r","\n").split("\n\n")
    for block in records:
        lines = []
        for line in block.split("\n"):
            if line.startswith("data:"):
                field = line[5:]
                lines.append(field[1:] if field.startswith(" ") else field)
        if lines:
            value = "\n".join(lines)
            if value != "[DONE]":
                yield json.loads(value)


def unpack(reply, stream):
    raw = reply.content
    events = []
    if stream:
        if reply.headers.get("content-type","").split(";")[0].strip().lower() != "text/event-stream":
            raise ValueError("bad SSE media type")
        events = list(sse_events(raw))
        terminal = [e for e in events if e["type"] in ("response.completed", "response.incomplete",
                                                        "response.failed")]
        if len(terminal) != 1 or events[-1] != terminal[0]:
            raise ValueError("missing unique final streaming response")
        doc = terminal[0]["response"]
    else:
        doc = reply.json()
    return doc, events


def billing_fields(doc, exact):
    usage = doc["usage"]
    inp, out = usage["input_tokens"], usage["output_tokens"]
    cache = (usage.get("input_tokens_details") or {}).get("cached_tokens", 0)
    reasoning = (usage.get("output_tokens_details") or {}).get("reasoning_tokens", 0)
    if (doc.get("model") != MODEL or doc.get("service_tier") not in (None,"default") or
        not credible_id(doc.get("id")) or not all(type(n) is int for n in (inp,out,cache,reasoning)) or
        not (0 <= cache <= inp <= exact and 0 <= reasoning <= out <= MODEL_MAX_OUTPUT)):
        raise ValueError("identity or usage mismatch")
    return dict(actual_model=MODEL,response_id=doc["id"],input_tokens=inp,output_tokens=out,
                cached_tokens=cache,reasoning_tokens=reasoning)


def validate_delivery(doc, events, allowed):
    if doc.get("status") not in ("completed", "incomplete"):
        raise ValueError("provider terminal state")
    for e in events:
        name = e["type"]
        if name in ("response.output_item.added", "response.output_item.done"):
            validate_output_item(e["item"], allowed)
        if e.get("response", {}).get("id", doc["id"]) != doc["id"]:
            raise ValueError("mixed response streams")
    for item in doc["output"]:
        validate_output_item(item, allowed)


def tls_rejected(exc):
    while exc is not None:
        if isinstance(exc, ssl.SSLCertVerificationError):
            return True
        exc = exc.__cause__ or exc.__context__
    return False


def http_label(phase,reply):
    label = f"{phase}_http_{reply.status_code}"
    try:
        error=reply.json()["error"]
        for name in ("code","param"):
            value=credible_id(error.get(name))
            if value:
                label += "_"+value
    except (TypeError,KeyError,ValueError,AttributeError):
        pass
    return label


class OpenAI:
    def __init__(self, key, transport=None):
        self.client = httpx.Client(headers={"Authorization":"Bearer "+key},
            timeout=httpx.Timeout(None, connect=30), follow_redirects=False, transport=transport)

    def count(self, prepared):
        reply = self.client.post(COUNT,json={k:v for k,v in prepared.items() if k in COUNT_FIELDS})
        if reply.status_code != 200:
            raise Rejected(502, http_label("count",reply))
        result = reply.json()
        n = result["input_tokens"]
        if result.get("object") != "response.input_tokens" or type(n) is not int or n < 0:
            raise ValueError(COUNTER_MESSAGE)
        return n

    def infer(self, prepared, call):
        return self.client.post(RESPONSES,json=prepared,headers={"X-Client-Request-Id":call})


class Relay:
    def __init__(self, ledger, provider, budget, busy_type):
        self.journal = Journal(ledger)
        self.provider, self.budget, self.busy_type = provider, budget, busy_type
        self.first = threading.Condition()
        self.first_state = "waiting"


    def handle(self, stage, arm, phase, original):
        with self.first:
            while self.first_state == "checking":
                self.first.wait()
            if self.first_state == "failed":
                raise Rejected(409,"first formal request failed; inspect its receipt")
            first = self.first_state == "waiting"
            if first:
                self.first_state = "checking"
        try:
            result = self._handle(stage,arm,phase,original)
        except BaseException:
            if first:
                with self.first:
                    self.first_state = "failed"
                    self.first.notify_all()
            raise
        if first:
            with self.first:
                self.first_state = "passed"
                self.first.notify_all()
        return result

    def _handle(self,stage,arm,phase,original):
        try:
            body, allowed = prepare(original)
        except (KeyError,ValueError,TypeError,AttributeError) as err:
            call = self.journal.begin(stage,arm,phase,hashlib.sha256(dumps(original)).hexdigest())
            label = str(err) if isinstance(err,ValueError) and re.fullmatch(r"[a-zA-Z0-9_, -]{1,180}",str(err)) else "unsupported_request"
            self.journal.update(call,status="pre_send_error",ended=time.time(),error=label)
            raise Rejected(400,label)
        sha = hashlib.sha256(dumps(body)).hexdigest()
        call = self.journal.begin(stage,arm,phase,sha)
        sent = False
        reserved = False
        settled = False
        receipt = {}
        try:
            exact = self.provider.count(body)
            self.journal.update(call, status="waiting_for_budget")
            while True:
                try:
                    reserve = self.budget.try_reserve(call,MODEL,exact,
                                    max_output_tokens=MODEL_MAX_OUTPUT, request_hash=sha)
                    break
                except self.busy_type:
                    time.sleep(0.3)
            reserved = True
            self.journal.update(call,status="dispatch",sent_at=time.time(),reserved_nanos=reserve)
            sent = True
            reply = self.provider.infer(body,call)
            upstream_id = credible_id(reply.headers.get("x-request-id"))
            if upstream_id:
                self.journal.update(call,upstream_request_id=upstream_id)
            if reply.status_code != 200:
                raise Rejected(502, http_label("inference",reply))
            doc, events = unpack(reply,body.get("stream",False))
            receipt = billing_fields(doc,exact)
            upper = self.budget.settle(call,receipt["response_id"],MODEL,receipt["input_tokens"],
                                       receipt["output_tokens"],cached_tokens=receipt["cached_tokens"])
            settled = True
            receipt["upper_nanodollars"] = upper
            validate_delivery(doc,events,allowed)
            self.journal.update(call,status="settled",ended=time.time(),**receipt)
            return reply.headers.get("content-type","application/json"), reply.content
        except Exception as err:
            unsent = not sent or tls_rejected(err)
            label = err.label if isinstance(err,Rejected) else type(err).__name__
            if reserved and not settled:
                try:
                    self.budget.fail(call,label,definitely_unsent=unsent)
                except Exception:
                    # Invalid unique-ID receipts may already have been frozen by settle().
                    label += "_budget_review"
            status = "pre_send_error" if unsent else ("settled_rejected" if settled else "unknown")
            self.journal.update(call,status=status,ended=time.time(),error=label,**receipt)
            raise Rejected(502 if sent else 409, label)


class Handler(BaseHTTPRequestHandler):
    # Silence default logs, including URL routing identifiers and request headers.
    def log_message(self, *_):
        pass

    def reply(self, status, content_type, body):
        self.send_response(status)
        self.send_header("Content-Type",content_type)
        self.send_header("Content-Length",str(len(body)))
        self.send_header("Cache-Control","no-store")
        self.end_headers()
        self.wfile.write(body)

    def dispatch(self):
        auth = self.headers.get("Authorization","")
        if not hmac.compare_digest(auth.encode(), self.server.auth):
            raise Rejected(401, "local authorization required")
        match = PATH_RE.fullmatch(self.path)
        if not match:
            raise Rejected(404, "unknown local route")
        stage,arm,phase,endpoint = match.groups()
        try:
            uuid.UUID(stage)
        except ValueError:
            raise Rejected(400, "invalid routing identifier")
        if self.command == "GET" and endpoint == "receipts":
            return "application/json", dumps(self.server.relay.journal.receipts(stage,arm,phase))
        if self.command != "POST" or endpoint != "responses":
            raise Rejected(405, "method")
        try:
            length = int(self.headers["Content-Length"])
            if length < 0:
                raise ValueError("length")
            raw = self.rfile.read(length)
            encoding = self.headers.get("content-encoding", "identity").lower()
            if encoding == "zstd":
                import zstandard
                with zstandard.ZstdDecompressor().stream_reader(raw) as source:
                    raw = source.read()
            elif encoding == "gzip":
                raw = gzip.decompress(raw)
            elif encoding != "identity":
                raise ValueError("encoding")
            payload = json.loads(raw)
        except Exception:
            raise Rejected(400, "request body is not readable JSON")
        return self.server.relay.handle(stage,arm,phase,payload)

    def do_POST(self):
        try:
            content_type,body = self.dispatch()
            self.reply(200,content_type,body)
        except Rejected as exc:
            self.reply(exc.status,"application/json",dumps({"error":{"message":exc.label,"type":"local_governor"}}))
        except (ConnectionError, BrokenPipeError):
            pass

    do_GET = do_POST


def main():
    from budget import Budget, CapacityBusy
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ready", required=True, type=Path)
    parser.add_argument("--ledger", required=True, type=Path)
    parser.add_argument("--old-ledger", type=Path, default=Path("/workspace/wiki-eval-timing/usage.sqlite3"))
    parser.add_argument("--calibration", type=Path)
    args=parser.parse_args()
    key = os.environ["OPENAI_API_KEY"]
    local = os.environ["WIKI_EVAL_LOCAL_TOKEN"]
    if not key or not local or hmac.compare_digest(key,local):
        raise ValueError("missing or non-distinct relay credentials")
    if args.ready.exists():
        raise ValueError("refusing stale ready file")
    os.umask(0o077)
    relay=Relay(args.ledger,OpenAI(key),Budget(args.ledger,args.old_ledger,args.calibration),CapacityBusy)
    with ThreadingHTTPServer(("127.0.0.1",0),Handler) as server:
        server.auth=("Bearer "+local).encode()
        server.relay=relay
        tmp=args.ready.with_suffix(".tmp")
        tmp.write_bytes(dumps({"url":"http://127.0.0.1:"+str(server.server_port)}))
        tmp.replace(args.ready)
        server.serve_forever()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("Local relay failed:",type(exc).__name__,file=sys.stderr)
        sys.exit(1)
