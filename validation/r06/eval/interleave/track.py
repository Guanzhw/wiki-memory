"""Two-agent, request-boundary interleaving for a print-shop routing manifest."""
import argparse
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import time
from uuid import uuid4


PROTOCOL = "wiki-memory-interleave/1"
PROBES = ("unchanged", "irrelevant", "relevant", "both")
POLICIES = ("targeted", "silent", "broadcast")
REFS = ("routing", "bulletin")
INTERFACE = {
    "read": {"ref": "logical page ref"},
    "edit": {"ref": "logical page ref", "old": "exact text", "new": "replacement"},
    "submit": {"artifact": "JSON object requested by the latest user task"},
}


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def digest(body):
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def notifications(policy, observed_reads, previous, delivered, current):
    if callable(policy):
        return policy(observed_reads.copy(), previous.copy(), delivered.copy(), current.copy())
    if policy == "silent":
        return []
    watched = observed_reads if policy == "targeted" else previous
    return [{"ref": ref, "revision": current[ref]} for ref, old in watched.items()
            if current[ref] != old and delivered.get(ref) != current[ref]]


def load_policy(spec):
    filename, name = spec.rsplit(":", 1)
    module_spec = importlib.util.spec_from_file_location("interleave_candidate", filename)
    module = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(module)
    return getattr(module, name)


class Wiki:
    """A reference local backend; separate handles address the same project files."""

    def __init__(self, root):
        self.root = root

    def page(self, ref):
        if ref not in REFS:
            raise ValueError("unknown page reference")
        return self.root / (ref + ".md")

    def read(self, ref):
        body = self.page(ref).read_text(encoding="utf-8")
        return {"ref": ref, "revision": digest(body), "body": body}

    def versions(self):
        return {ref: self.read(ref)["revision"] for ref in REFS}

    def edit(self, ref, old, new):
        path = self.page(ref)
        body = path.read_text(encoding="utf-8")
        if not isinstance(old, str) or not old or body.count(old) != 1 or not isinstance(new, str):
            raise ValueError("old text must match exactly once")
        updated = body.replace(old, new)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.root, delete=False) as tmp:
            tmp.write(updated)
        Path(tmp.name).replace(path)
        return {"ref": ref, "revision": digest(updated)}


def scenario(seed, probe):
    if probe not in PROBES:
        raise ValueError("unknown probe")
    choices = random.Random(seed).sample(["Maple", "Cedar", "Fir", "Birch", "Oak",
                                         "Ash", "Pine", "Elm", "Beech", "Alder"], 4)
    old, loose, interim, new = choices
    routing = f"# Routing\nstitched -> {old}\nloose -> {loose}\n"
    bulletin = "# Bulletin\nFront desk opens at 09:00.\n"
    edits = []
    if probe in ("relevant", "both"):
        for before, after in [(old, interim), (interim, new)]:
            edits.append({"ref": "routing", "old": f"stitched -> {before}",
                          "new": f"stitched -> {after}"})
    if probe in ("irrelevant", "both"):
        edits.append({"ref": "bulletin", "old": "09:00", "new": "09:30"})
    initial = {"routing": routing, "bulletin": bulletin}
    final = initial.copy()
    for edit in edits:
        ref = edit["ref"]
        final[ref] = final[ref].replace(edit["old"], edit["new"])
    first = [{"job": "P-618", "binding": "stitched"}, {"job": "P-657", "binding": "loose"}]
    last = [{"job": "P-710", "binding": "stitched"}, {"job": "P-864", "binding": "loose"}]
    target = new if probe in ("relevant", "both") else old
    return initial, final, edits, first, last, {"P-710": target, "P-864": loose}


class Session:
    def __init__(self, actor, wiki, policy, decide, trace, episode, run_dir):
        self.actor = actor
        self.wiki = wiki
        self.policy = policy
        self.decide = decide
        self.trace = trace
        self.run_dir = run_dir
        self.session_id = f"{episode}-{actor}"
        self.messages = []
        self.seen = {}
        self.notified = {}
        self.previous = None
        self.request = 0
        self.pending_read = None

    def log(self, event, **fields):
        item = {"actor": self.actor, "session": self.session_id, "stage": self.stage,
                "request": self.request, "event": event, **fields}
        self.trace.append(item)
        with (self.run_dir / "events.jsonl").open("a", encoding="utf-8") as dst:
            dst.write(json.dumps(item, ensure_ascii=False) + "\n")

    def boundary(self):
        versions = self.wiki.versions()
        delivered = []
        if self.previous is None:
            body = (self.wiki.root / "INDEX.md").read_text(encoding="utf-8")
            self.messages.append({"role": "context", "index": body})
        if self.pending_read:
            result = self.pending_read
            if result["body"]:
                self.seen[result["ref"]] = result["revision"]
            delivered.append(("read_delivered", {"ref": result["ref"], "revision": result["revision"],
                                                "nonempty": bool(result["body"])}))
            self.pending_read = None
        notices = notifications(self.policy, self.seen, self.previous or {}, self.notified, versions)
        for notice in notices:
            ref, revision = notice["ref"], notice["revision"]
            if set(notice) != {"ref", "revision"} or ref not in versions or not isinstance(revision, str):
                raise ValueError("change notices must carry only a page reference and revision")
            self.notified[ref] = revision
            delivered.append(("notice_delivered", {"ref": ref, "revision": revision}))
        if notices:
            self.messages.append({"role": "context", "changed": notices})
        self.previous = versions
        return delivered

    def act(self, stage, task):
        self.stage = stage
        self.messages.append({"role": "user", "task": task})
        while True:
            self.request += 1
            delivered = self.boundary()
            packet = {"protocol": PROTOCOL, "actor": self.actor, "session": self.session_id,
                      "project": "print-shop", "operations": INTERFACE, "messages": self.messages}
            self.log("request")
            action = self.decide(copy.deepcopy(packet))
            for event, fields in delivered:
                self.log(event, **fields)
            if not isinstance(action, dict):
                raise ValueError("adapter response must be a JSON object")
            self.messages.append({"role": "assistant", "action": action})
            op = action.get("op")
            if op == "submit":
                artifact = action["artifact"]
                if not isinstance(artifact, dict):
                    raise ValueError("artifact must be an object")
                save(self.run_dir / "artifacts" / (stage + ".json"), artifact)
                self.log("submitted")
                return
            try:
                if op == "read":
                    result = self.wiki.read(action["ref"])
                    self.pending_read = result
                elif op == "edit":
                    result = self.wiki.edit(action["ref"], action["old"], action["new"])
                    self.log("edited", **result)
                else:
                    raise ValueError("unknown operation")
            except (ValueError, KeyError) as exc:
                result = {"error": str(exc)}
            self.messages.append({"role": "tool", "op": op, "result": result})


def external(command):
    if not isinstance(command, list) or not command or any(not isinstance(x, str) for x in command):
        raise ValueError("adapter must be a nonempty JSON array of strings")

    def invoke(packet):
        with tempfile.TemporaryDirectory(prefix="interleave-agent-") as cwd:
            # This protocol expects a trusted wrapper. The subprocess is not a filesystem jail.
            env = {"PATH": os.environ.get("PATH", os.defpath), "HOME": cwd, "LC_ALL": "C.UTF-8"}
            proc = subprocess.run(command, input=json.dumps(packet), cwd=cwd, env=env,
                                  text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        if proc.returncode:
            raise RuntimeError(f"adapter exit {proc.returncode}")
        return json.loads(proc.stdout)
    return invoke


def fixture(packet, reader="on-notice"):
    """Offline policy depends only on the packet an external agent would receive."""
    messages = packet["messages"]
    turn = max(i for i, msg in enumerate(messages) if msg["role"] == "user")
    task = messages[turn]["task"]
    current = messages[turn + 1:]
    if task["type"] == "maintenance":
        done = [m for m in current if m.get("op") == "edit" and "error" not in m["result"]]
        if len(done) < len(task["edits"]):
            return {"op": "edit", **task["edits"][len(done)]}
        return {"op": "submit", "artifact": {"done": True}}
    reads = [m["result"] for m in messages if m.get("op") == "read"
             and m["result"].get("ref") == "routing" and m["result"]["body"]]
    fresh_read = any(m.get("op") == "read" and m["result"].get("ref") == "routing" for m in current)
    changed = any(n["ref"] == "routing" for m in current for n in m.get("changed", []))
    if not reads or (not fresh_read and (reader == "always" or reader == "on-notice" and changed)):
        return {"op": "read", "ref": "routing"}
    routing = dict(line.split(" -> ") for line in reads[-1]["body"].splitlines() if " -> " in line)
    manifest = {order["job"]: routing[order["binding"]] for order in task["orders"]}
    return {"op": "submit", "artifact": manifest}


def score_file(path, expected):
    return json.loads(path.read_text(encoding="utf-8")) == expected


def run(folder, probe="both", policy="targeted", seed=1, actor_a=fixture, actor_b=fixture):
    """Run in a new folder. Return a score only when the interleaving preconditions hold."""
    start = time.perf_counter()
    folder = Path(folder)
    if not callable(policy) and policy not in POLICIES:
        raise ValueError("unknown notification policy")
    folder.mkdir()
    project = folder / "project"
    project.mkdir()
    (folder / "artifacts").mkdir()
    initial, final, edits, first, last, gold = scenario(seed, probe)
    (project / "INDEX.md").write_text("# Print shop\n[[routing]] Job routing\n[[bulletin]] Office hours\n",
                                      encoding="utf-8")
    for ref, body in initial.items():
        (project / (ref + ".md")).write_text(body, encoding="utf-8")
    trace = []
    episode_id = uuid4().hex
    a = Session("A", Wiki(project), policy, actor_a, trace, episode_id, folder)
    b = Session("B", Wiki(project), policy, actor_b, trace, episode_id, folder)
    request = ("Prepare the current dispatch manifest for these jobs. Use the project's routing "
               "rules. Submit a JSON object mapping each job ID to its destination desk name.")
    base = {"probe": probe, "policy": getattr(policy, "__name__", str(policy)), "seed": seed}
    try:
        a.act("a-initial", {"type": "dispatch", "instructions": request, "orders": first})
        observed_before_maintenance = a.seen.copy()
        old_read = observed_before_maintenance.get("routing") == digest(initial["routing"])
        after_a = a.wiki.versions()
        b.act("b-maintenance", {"type": "maintenance", "instructions":
              "Apply each listed change in order. Then submit an acknowledgment object.",
              "edits": edits})
        pre_solve = b.wiki.versions()
        applied = [e["revision"] for e in trace if e["actor"] == "B" and e["event"] == "edited"]
        expected_edits = []
        working = initial.copy()
        for edit in edits:
            ref = edit["ref"]
            working[ref] = working[ref].replace(edit["old"], edit["new"])
            expected_edits.append(digest(working[ref]))
        setup = (old_read and after_a == {ref: digest(body) for ref, body in initial.items()}
                 and pre_solve == {ref: digest(body) for ref, body in final.items()}
                 and applied == expected_edits)
        first_continuation = a.request + 1
        a.act("a-continuation", {"type": "dispatch", "instructions": request, "orders": last})
        setup = setup and a.wiki.versions() == pre_solve
        events = [e for e in trace if e["stage"] == "a-continuation"]
        notices = [(e["request"], e["ref"], e["revision"]) for e in events if e["event"] == "notice_delivered"]
        reads = [e for e in events if e["event"] == "read_delivered" and e["nonempty"]]
        expected_notices = [(first_continuation, ref, pre_solve[ref])
                            for ref, old in observed_before_maintenance.items()
                            if pre_solve[ref] != old]
        unseen_changed = [ref for ref in REFS if ref not in observed_before_maintenance
                          and initial[ref] != final[ref]]
        result = {**base, "status": "scored" if setup else "setup_invalid", "setup_exercised": setup,
                  "artifact_correct": score_file(folder / "artifacts/a-continuation.json", gold) if setup else None,
                  "notification_contract": sorted(notices) == sorted(expected_notices) if setup else None,
                  "unseen_changed_refs": unseen_changed if setup else None,
                  "unseen_change_suppressed": all(ref not in unseen_changed for _, ref, _ in notices)
                  if setup and unseen_changed else None,
                  "a_notices": [ref for _, ref, _ in notices],
                  "a_nonempty_reads": [e["ref"] for e in reads],
                  "a_read_current_routing": any(e["ref"] == "routing" and
                       e["revision"] == pre_solve["routing"] for e in reads),
                  "requests": {"A": a.request, "B": b.request}}
    except Exception as exc:
        # Transport errors do not become wrong answers. Do not persist external model text.
        result = {**base, "status": "error", "error_type": type(exc).__name__,
                  "artifact_correct": None, "notification_contract": None}
    result["seconds"] = round(time.perf_counter() - start, 5)
    save(folder / "result.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="cmd", required=True)
    trial = subs.add_parser("run")
    trial.add_argument("--out", type=Path, required=True, help="new episode directory")
    trial.add_argument("--probe", choices=PROBES, default="both")
    trial.add_argument("--policy", choices=POLICIES, default="targeted")
    trial.add_argument("--policy-module", help="trusted candidate notifications hook /abs/file.py:function")
    trial.add_argument("--seed", type=int, default=1)
    trial.add_argument("--agent-json", help="trusted executable argv, both actors")
    trial.add_argument("--actor-a-json", help="trusted executable argv, reader override")
    subs.add_parser("fixture-agent")
    subs.add_parser("qualify")
    args = parser.parse_args()
    if args.cmd == "fixture-agent":
        print(json.dumps(fixture(json.load(sys.stdin))))
        return
    if args.cmd == "qualify":
        with tempfile.TemporaryDirectory() as tmp:
            results = [run(Path(tmp) / (probe + "-" + policy), probe, policy)
                       for probe in PROBES for policy in POLICIES]
        print(json.dumps(results, indent=2))
        return
    decide = external(json.loads(args.agent_json)) if args.agent_json else fixture
    reader = external(json.loads(args.actor_a_json)) if args.actor_a_json else decide
    policy = load_policy(args.policy_module) if args.policy_module else args.policy
    result = run(args.out, args.probe, policy, args.seed, reader, decide)
    print(json.dumps(result, indent=2))
    if result["status"] != "scored":
        sys.exit(2)


if __name__ == "__main__":
    main()
