"""v2.1 stdio adapter for a fresh Codex CLI turn routed to the local receipt proxy."""
import argparse
import hashlib
import time
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener
import uuid

from codex_tools import Stage

HERE = Path(__file__).resolve().parent
CODEX = "/opt/codex/bin/codex"
MODEL = "gpt-6-luna"
FLAGS = ["shell_tool", "unified_exec", "view_image", "apps", "multi_agent", "code_mode",
         "shell_snapshot", "code_mode_host", "skill_search", "skill_mcp_dependency_install"]


def prepare(packet, stage):
    phase, arm = packet["phase"], packet["arm"]
    if (packet["protocol"] != "wiki-memory-eval/1" or phase not in ("ingest","solve")
        or arm not in ("wiki","raw","none") or (phase == "ingest" and arm != "wiki")
        or packet["memory_dir"] != "memory" or packet["work_dir"] != "work"
        or packet.get("index") not in (None,"memory/INDEX.md") or not isinstance(packet["prompt"],str)):
        raise ValueError("Invalid stage packet")
    if arm == "none" and (packet.get("index") or any((stage.root / "memory").iterdir())):
        raise ValueError("Nonempty no-memory stage")
    prompt = ["You are in a fresh project session. Use the supplied episode tools and the project materials.", packet["prompt"]]
    if packet.get("index"):
        prompt.extend(["Project INDEX:", stage.index().read_text(encoding="utf-8")])
    if phase == "ingest":
        source = stage.root / "session.txt"
        if packet.get("history_file") != "session.txt" or source.is_symlink() or not source.is_file():
            raise ValueError("Invalid stage history")
        prompt.extend(["The completed project observation follows:", source.read_text(encoding="utf-8")])
    else:
        if "history_file" in packet:
            raise ValueError("Unexpected solve history field")
        prompt.append("List and read work files as needed. Search or read project memory as useful. Submit the requested JSON with ANSWER.")
    return "\n\n".join(prompt)


def catalog(private, model):
    # Keep the exact bundled model entry and its reasoning defaults. Select the normal
    # Responses function surface so the gateway can validate individual MCP calls.
    clean_env = {"PATH":os.defpath,"HOME":str(private/"home"),"CODEX_HOME":str(private/"runtime")}
    raw = subprocess.check_output([CODEX,"debug","models","--bundled"], env=clean_env, stderr=subprocess.DEVNULL)
    models = json.loads(raw)
    matches = [entry for entry in models["models"] if entry["slug"] == model]
    if len(matches) != 1:
        raise ValueError("Missing bundled model descriptor")
    entry = matches[0]
    entry.update(tool_mode=None, multi_agent_version=None, use_responses_lite=False,
                 supports_search_tool=False, node_repl_disabled=True,experimental_supported_tools=[])
    models["models"] = [entry]
    dest = private / "model-catalog.json"
    dest.write_text(json.dumps(models),encoding="utf-8")
    return dest


def build_command(stage, private, root, stage_id, arm, model):
    base = f"{root}/stage/{stage_id}/{arm}/{stage.phase}/v1"
    cmd = [CODEX, "--no-daemon", "--ask-for-approval", "never", "exec",
           "--skip-git-repo-check", "--ephemeral", "--ignore-user-config",
           "--ignore-rules", "--sandbox", "read-only", "--cd", str(private / "work"),
           "--model", model, "--json"]
    for feat in FLAGS:
        cmd.extend(["--disable", feat])
    cmd.extend(["--enable", "skip_host_skill_discovery"])
    options = [
        'web_search="disabled"', 'model_provider="evaluation"', "model_catalog_json="+json.dumps(str(catalog(private,model))),
        'shell_environment_policy.inherit="none"', 'project_doc_max_bytes=0',
        'model_providers.evaluation.name="Evaluation"', 'model_providers.evaluation.wire_api="responses"',
        "model_providers.evaluation.base_url="+json.dumps(base), 'model_providers.evaluation.env_key="WIKI_EVAL_LOCAL_TOKEN"',
        'model_providers.evaluation.request_max_retries=0', 'model_providers.evaluation.stream_max_retries=0',
        'model_providers.evaluation.supports_websockets=false',
        'mcp_servers.episode.command='+json.dumps(sys.executable),
        'mcp_servers.episode.args='+json.dumps(["-IB",str(HERE / "codex_tools.py"),
                                                 str(stage.root),stage.phase,str(stage.audit)]),
        'mcp_servers.episode.required=true', 'mcp_servers.episode.default_tools_approval_mode="approve"',
    ]
    for option in options:
        cmd.extend(["-c", option])
    return [*cmd,"-"], base


def connection(root):
    parts = urlsplit(root)
    if parts.scheme != "http" or parts.hostname != "127.0.0.1" or not parts.port or parts.path not in ("","/") or parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError("Expected an explicit loopback receipt proxy URL")
    return root.rstrip("/")


def run(packet, cwd, root, token, model=MODEL, evidence=None):
    if model != MODEL:
        raise ValueError("Unapproved model")
    root = connection(root)
    with tempfile.TemporaryDirectory(prefix="episode-host-",dir="/tmp") as tmp:
        private = Path(tmp)
        for name in ("home","runtime","work","tmp"):
            (private / name).mkdir(mode=0o700)
        stage = Stage(cwd, packet["phase"], private / "tool-audit.jsonl")
        prompt = prepare(packet, stage)
        stage_id = uuid.uuid4().hex
        cmd, base = build_command(stage,private,root,stage_id,packet["arm"],model)
        # Codex's environment contains only a token for this loopback proxy. Codex sessions and MCP
        # start outside the host benchmark tree. The gateway checks model-visible and returned tools.
        env = {"HOME":str(private/"home"),"CODEX_HOME":str(private/"runtime"),
               "TMPDIR":str(private/"tmp"),"PATH":os.defpath,"LANG":"C.UTF-8",
               "WIKI_EVAL_LOCAL_TOKEN":token,"NO_PROXY":"127.0.0.1,localhost",
               "HTTP_PROXY":"http://127.0.0.1:1","HTTPS_PROXY":"http://127.0.0.1:1",
               "ALL_PROXY":"http://127.0.0.1:1"}
        evidence = Path(evidence) if evidence is not None else HERE / "stage-evidence"
        evidence.mkdir(parents=True,exist_ok=True)
        meta = {"stage":stage_id, "model":model, "phase":stage.phase, "arm":packet["arm"],
                "started":time.time(), "index_injected":bool(packet.get("index")),
                "packet_sha256":hashlib.sha256(json.dumps(packet,ensure_ascii=False,sort_keys=True,allow_nan=False).encode()).hexdigest(),
                "public_work_sha256":{f.relative_to(cwd / "work").as_posix():hashlib.sha256(f.read_bytes()).hexdigest()
                                       for f in sorted((cwd / "work").rglob("*")) if f.is_file()},
                "history_sha256":hashlib.sha256((cwd/"session.txt").read_bytes()).hexdigest() if stage.phase=="ingest" else None,
                "catalog_sha256":hashlib.sha256((private/"model-catalog.json").read_bytes()).hexdigest()}
        path = evidence / (stage_id + ".json")
        def persist():
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(meta,ensure_ascii=False)+"\n",encoding="utf-8")
            os.replace(tmp,path)
        persist()
        try:
            completed = subprocess.run(cmd, input=prompt, env=env,cwd=private/"work",text=True,capture_output=True)
            events = [json.loads(s) for s in completed.stdout.splitlines() if s.strip()]
            meta["exit"] = completed.returncode
            meta["events"] = [e.get("type") for e in events]
            if completed.returncode or not any(e.get("type")=="turn.completed" for e in events):
                raise RuntimeError(f"Codex did not complete stage {stage_id} (exit {completed.returncode})")
            request = Request(base + "/receipts",headers={"Authorization":"Bearer " + token})
            with build_opener(ProxyHandler({})).open(request,timeout=15) as response:
                proof = json.load(response)
            receipts = proof.get("calls", [])
            if (not receipts or proof.get("stage") != stage_id or proof.get("arm") != packet["arm"]
                or proof.get("phase") != stage.phase or proof.get("receipt_count") != len(receipts)
                or not all(r.get("actual_model") == model and r.get("status") == "settled" for r in receipts)):
                raise RuntimeError("Missing verified exact-model receipts for " + stage_id)
            meta["receipt_ids"] = [r["call_id"] for r in receipts]
            meta["status"] = "ok"
        except Exception as exc:
            meta["status"], meta["error_code"] = "error", type(exc).__name__
            raise
        finally:
            logs = [json.loads(s) for s in stage.audit.read_text().splitlines()] if stage.audit.exists() else []
            meta["tools"] = logs
            meta["ended"] = time.time()
            persist()
        return {"status":"ok", "metrics":{"input_tokens":sum(r["input_tokens"] for r in receipts),
                "output_tokens":sum(r["output_tokens"] for r in receipts),"tool_calls":len(logs),
                "nonempty_memory_reads":sum(x["nonempty_memory_read"] for x in logs)}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model",default=MODEL)
    args = parser.parse_args()
    try:
        result = run(json.load(sys.stdin),Path.cwd(),os.environ["WIKI_EVAL_PROXY_URL"],
                     os.environ["WIKI_EVAL_LOCAL_TOKEN"],args.model)
    except (OSError,ValueError,TypeError,RuntimeError,subprocess.SubprocessError,KeyError) as e:
        msg = str(e) if isinstance(e,RuntimeError) else type(e).__name__
        print(json.dumps({"status":"error","error":msg}), file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
