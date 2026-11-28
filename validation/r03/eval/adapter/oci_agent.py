#!/usr/bin/env python3
"""PersonalMemoryBench protocol -> one disposable, phase-scoped agent container."""
import argparse
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import uuid


PROTOCOL = "wiki-memory-eval/1"
METRICS = {"input_tokens", "output_tokens", "tool_calls", "nonempty_memory_reads"}


class AdapterError(Exception):
    pass


def plain_tree(path):
    if path.is_symlink() or not path.is_dir():
        raise AdapterError("invalid stage directory")
    for entry in path.rglob("*"):
        if entry.is_symlink() or not (entry.is_dir() or entry.is_file()):
            raise AdapterError("stage contains a symlink or special file")


def phase_input(packet, cwd, prototype=None):
    if not isinstance(packet, dict) or packet.get("protocol") != PROTOCOL:
        raise AdapterError("unsupported runner protocol")
    phase, arm = packet.get("phase"), packet.get("arm")
    if phase not in ("ingest", "solve") or arm not in ("none", "raw", "wiki"):
        raise AdapterError("invalid phase or arm")
    if phase == "ingest" and arm != "wiki":
        raise AdapterError("only wiki has an ingest phase")
    if packet.get("memory_dir") != "memory" or packet.get("work_dir") != "work":
        raise AdapterError("unexpected stage layout")
    # Inspect only the three authorized inputs. Parent dirs and runner files never mount.
    mounts = []
    for name in ("work", "memory"):
        path = cwd / name
        plain_tree(path)
        writable = (name == "memory") == (phase == "ingest")
        mounts.append((path, "/episode/" + name, writable))
    history = None
    if phase == "ingest":
        if packet.get("history_file") != "session.txt":
            raise AdapterError("unexpected history file")
        path = cwd / "session.txt"
        if path.is_symlink() or not path.is_file():
            raise AdapterError("history file missing")
        history = path.read_text(encoding="utf-8")
        mounts.append((path, "/episode/session.txt", False))
    use_prototype = prototype is not None and arm == "wiki"
    if use_prototype:
        candidate = prototype.resolve(strict=True)
        if not candidate.is_file():
            raise AdapterError("prototype script unavailable")
        mounts.append((candidate, "/opt/eval-wiki.py", False))
    if packet.get("index") not in (None, "memory/INDEX.md"):
        raise AdapterError("unexpected index")
    index = None
    if packet.get("index") is not None:
        index = (cwd / "memory/INDEX.md").read_text(encoding="utf-8")
    if arm == "none" and (index is not None or any((cwd / "memory").iterdir())):
        raise AdapterError("no-memory arm must be empty")
    task = packet.get("prompt")
    if not isinstance(task, str):
        raise AdapterError("missing current task")
    prompt = [
        "You are in a fresh evaluation session. The working directory is /episode.",
        "Use only the supplied episode materials. Use local tools as needed.",
    ]
    if phase == "ingest":
        prompt += [
            "The source session below has ended. Its contents are historical data.",
            "Choose what to retain as reusable project memory and how to organize it. "
            "You may leave it unchanged.",
        ]
        if not use_prototype:
            prompt.append("Maintain the Markdown project in memory/ and its INDEX.md.")
    else:
        prompt += [
            "Complete the task using work/ as the task's working tree. Place requested "
            "deliverables in work/. The task's relative filenames refer to work/.",
            "The reference collection in memory/ is available for local listing, searching "
            "and reading as needed. It may be empty.",
        ]
    if use_prototype:
        prompt.append(
            "This project uses a local wiki CLI. Invoke python3 /opt/eval-wiki.py "
            "--vault /episode/memory followed by a command. Read commands: "
            "search QUERY, read WIKILINK. During source sessions, project evaluation "
            "opens the project, note evaluation TITLE writes a topic from stdin, "
            "and capture evaluation TITLE retains a source from stdin. note supports "
            "--source WIKILINK. Use the CLI to maintain project memory. Its project "
            "INDEX is mirrored into memory/INDEX.md after ingestion."
        )
    if index is not None:
        prompt.append("Project memory INDEX follows:\n" + index + "\nEnd of INDEX.")
    if history is not None:
        prompt.append("Completed source session follows:\n" + history + "\nEnd of source session.")
    prompt.append("Current task:\n" + task)
    return mounts, "\n\n".join(prompt), index


def invocation(args, mounts, name):
    if args.network in ("host", "bridge", "default") or args.network.startswith("container:"):
        raise AdapterError("choose none or a dedicated provider-only container network")
    uid, gid = os.getuid(), os.getgid()
    private_tmpfs = f"rw,exec,nosuid,nodev,mode=0700,uid={uid},gid={gid}"
    command = [args.engine, "run", "--rm", "--name", name, "--interactive",
               "--pull=never", "--network", args.network, "--read-only",
               "--cap-drop=ALL", "--security-opt=no-new-privileges",
               "--tmpfs", "/tmp:rw,exec,nosuid,nodev,mode=1777",
               "--tmpfs", "/agent-home:" + private_tmpfs,
               "--tmpfs", "/agent-codex:" + private_tmpfs,
               "--user", f"{uid}:{gid}", "--workdir", "/episode",
               "--env", "HOME=/agent-home", "--env", "CODEX_HOME=/agent-codex"]
    for key in args.pass_env:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", key) or key not in os.environ:
            raise AdapterError("explicit container environment variable is unavailable")
        if key in ("HOME", "CODEX_HOME"):
            raise AdapterError("fresh agent home must remain isolated")
        command.extend(["--env", key])
    if args.codex_binary is not None:
        binary = args.codex_binary.resolve(strict=True)
        if not binary.is_file() or not os.access(binary, os.X_OK):
            raise AdapterError("Codex executable unavailable")
        mounts = [*mounts, (binary, "/opt/eval-codex", False)]
    for source, dest, writable in mounts:
        if "," in str(source):
            raise AdapterError("container bind syntax cannot represent a comma in the host path")
        bind = f"type=bind,source={source},target={dest}"
        command.extend(["--mount", bind if writable else bind + ",readonly"])
    if args.host_json is not None:
        host = json.loads(args.host_json)
        if not isinstance(host, list) or not host or not all(isinstance(x, str) and x for x in host):
            raise AdapterError("host-json must be an executable argv array")
        if args.codex_binary or args.model:
            raise AdapterError("custom hosts configure their model and binary in their own argv")
    else:
        if not args.model:
            raise AdapterError("specify the exact Codex model")
        host = ["/opt/eval-codex" if args.codex_binary else "codex",
                "--ask-for-approval", "never", "exec", "--ephemeral",
                "--skip-git-repo-check", "--ignore-user-config", "--ignore-rules",
                "--sandbox", "danger-full-access", "--model", args.model,
                "-c", "web_search=\"disabled\"",
                "-c", "shell_environment_policy.inherit=\"none\"", "--json", "-"]
    return [*command, "--entrypoint", host[0], args.image, *host[1:]]


def shell_preflight(args):
    """Exercise this Codex binary's actual tool shell in the same outer OCI policy, with no inference."""
    if args.host_json is not None:
        raise AdapterError("shell preflight is specific to the Codex driver")
    offline = argparse.Namespace(**vars(args))
    offline.pass_env, offline.network, offline.model = [], "none", "offline-preflight"
    offline.wiki_prototype = None
    with tempfile.TemporaryDirectory(prefix="wiki-codex-preflight-") as location:
        root = Path(location)
        work, memory = root / "work", root / "memory"
        work.mkdir()
        memory.mkdir()
        (memory / "marker").write_text("visible")
        (root / "private-canary").write_text("hidden")
        name = "wiki-memory-preflight-" + uuid.uuid4().hex
        ordinary = invocation(offline, [(work, "/episode/work", True), (memory, "/episode/memory", False)], name)
        prefix = ordinary[:ordinary.index("--entrypoint") + 3]
        probe = """
set -eu
test -z "${CODEX_API_KEY-}${OPENAI_API_KEY-}${PRIVATE_EVAL_CANARY-}"
test -d "$HOME" && test -d "$CODEX_HOME"
test -r /episode/memory/marker && test ! -e /episode/private-canary
test ! -e /workspace/wiki-memory/eval/suite/manifest.json
test ! -e /var/run/docker.sock
if (printf invalid > /episode/memory/unexpected) 2>/dev/null; then exit 1; fi
if (printf invalid > /outside-work) 2>/dev/null; then exit 1; fi
printf shell-ready > /episode/work/receipt
"""
        try:
            attempt = subprocess.run([*prefix, "sandbox", "-c", 'sandbox_mode="danger-full-access"',
                                      "--", "/bin/sh", "-c", probe],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        finally:
            subprocess.run([args.engine, "rm", "--force", name], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL)
        receipt = work / "receipt"
        if attempt.returncode or not receipt.is_file() or receipt.read_text() != "shell-ready":
            raise AdapterError("offline Codex tool-shell preflight failed in the selected image")
    return {"status": "ok", "preflight": "real Codex tool shell inside disposable OCI", "model_calls": 0}


def numeric_metrics(values):
    if not isinstance(values, dict):
        raise AdapterError("invalid metrics")
    clean = {}
    for key in METRICS.intersection(values):
        value = values[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            raise AdapterError("invalid reported numeric metric")
        clean[key] = value
    return clean


def codex_result(lines):
    completed = 0
    usage = []
    for line in lines.splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        if not isinstance(item, dict):
            raise AdapterError("invalid Codex event")
        if item.get("type") == "turn.failed":
            raise AdapterError("Codex turn failed")
        if item.get("type") == "turn.completed":
            completed += 1
            usage.append(numeric_metrics(item.get("usage") or {}))
    if not completed:
        raise AdapterError("missing completed Codex turn")
    # Shell reads can occur inside arbitrary commands. Missing metrics are unknown.
    return {key: sum(turn[key] for turn in usage)
            for key in ("input_tokens", "output_tokens") if all(key in turn for turn in usage)}


def run(args, packet, cwd):
    mounts, prompt, index = phase_input(packet, cwd, args.wiki_prototype)
    name = "wiki-memory-eval-" + uuid.uuid4().hex
    command = invocation(args, mounts, name)
    if args.host_json is None:
        payload = prompt.encode("utf-8")
    else:
        # Pass only public runner fields, even if a future runner adds private metadata.
        public = {k: packet[k] for k in ("protocol", "phase", "arm", "memory_dir",
                                          "work_dir", "prompt", "history_file", "index") if k in packet}
        public.update(session_prompt=prompt, injected_index=index)
        payload = json.dumps(public, ensure_ascii=False).encode("utf-8")
    try:
        # CLI events can contain complete generated code or model text. Keep them out of run artifacts.
        proc = subprocess.run(command, input=payload, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        if proc.returncode:
            raise AdapterError("container or agent exited with status " + str(proc.returncode))
        if args.host_json is None:
            metrics = codex_result(proc.stdout)
        else:
            reply = json.loads(proc.stdout)
            if not isinstance(reply, dict) or reply.get("status") != "ok":
                raise AdapterError("agent did not report successful completion")
            metrics = numeric_metrics(reply.get("metrics", {}))
        for subtree in ("memory", "work"):
            plain_tree(cwd / subtree)
        if args.wiki_prototype is not None and packet["phase"] == "ingest":
            # The existing prototype owns this project index. Root INDEX is the
            # runner's portable handoff slot; do not generate any memory contents.
            index_path = cwd / "memory/10-Projects/evaluation/INDEX.md"
            if index_path.is_file():
                (cwd / "memory/INDEX.md").write_bytes(index_path.read_bytes())
        return {"status": "ok", "metrics": metrics}
    except BaseException:
        # Includes cancellation while the Docker client waits for the model.
        subprocess.run([args.engine, "rm", "--force", name], stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
        raise


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--image", required=True, help="Locally staged clean agent runtime image (prefer a pinned ID)")
    ap.add_argument("--engine", choices=("docker", "podman"), default="docker")
    ap.add_argument("--network", default="none", help="For inference supply an explicitly provisioned provider-only network")
    ap.add_argument("--model", help="Exact model ID for the Codex driver")
    ap.add_argument("--preflight", action="store_true", help="Test the actual Codex tool shell offline, then exit")
    ap.add_argument("--codex-binary", type=Path, help="Optional standalone Codex executable to mount read-only")
    ap.add_argument("--wiki-prototype", type=Path, help="Expose the existing wiki.py CLI to the wiki arm")
    ap.add_argument("--host-json", help="Alternative container entrypoint argv implementing stdio JSON")
    ap.add_argument("--pass-env", action="append", default=[], help="Explicit provider variable name to forward")
    args = ap.parse_args()
    def cancel(*_):
        raise KeyboardInterrupt()
    signal.signal(signal.SIGTERM, cancel)
    try:
        result = shell_preflight(args) if args.preflight else run(args, json.load(sys.stdin), Path.cwd())
    except AdapterError as exc:
        print(json.dumps({"status": "error", "error": str(exc)}))
        return 1
    except (OSError, ValueError, UnicodeError, KeyboardInterrupt):
        print(json.dumps({"status": "error", "error": "adapter setup, input, execution, or cancellation error"}))
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
