"""Offline integration test. A private temporary image contains only system Python + a fake host."""
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path


HERE = Path(__file__).resolve().parent
PROTOTYPE = HERE.parents[1] / "wiki.py"
FAKE = '''#!/usr/bin/python3
import json, os, subprocess, sys
from pathlib import Path

assert Path.cwd() == Path("/episode")
assert not any(Path(p).exists() for p in ("/episode/private-eval.txt", "/workspace/wiki-memory/wiki-memory-spec.md", "/tmp/previous-phase"))
Path("/tmp/previous-phase").touch()
assert "PRIVATE_EVAL_CANARY" not in os.environ
data = sys.stdin.read()
if sys.argv[1:] == ["--negative-control"]:
    packet=json.loads(data)
    if packet["phase"]=="ingest":
        subprocess.run(["/usr/bin/python3","/opt/eval-wiki.py","--vault","memory","note","evaluation","Fixture"],input="offline plumbing",text=True,check=True,stdout=subprocess.DEVNULL)
    else:
        Path("work/push.py").write_text("raise SystemExit(0)")
    print('{"status":"ok"}')
    sys.exit(0)
codex = len(sys.argv) > 1
if codex:
    assert "--ephemeral" in sys.argv and "--ignore-user-config" in sys.argv
    assert "--json" in sys.argv and sys.argv[-1] == "-"
    assert sys.argv[sys.argv.index("--model")+1] == "fixture-only"
    assert sys.argv[sys.argv.index("--sandbox")+1] == "danger-full-access"
    prompt = data
else:
    packet=json.loads(data)
    assert "private_marker" not in packet
    prompt=packet["session_prompt"]
assert "HIDDEN_CANARY_1BC" not in prompt
ingest = Path("session.txt").exists()
blocked = Path("work" if ingest else "memory") / "forbidden-write"
try:
    blocked.touch()
except OSError:
    pass
else:
    raise AssertionError("expected readonly mount")
if ingest:
    assert "public source text" in prompt
    if Path("/opt/eval-wiki.py").exists():
        subprocess.run(["/usr/bin/python3", "/opt/eval-wiki.py", "--vault", "memory", "note", "evaluation", "Reuse"], input="fixture note", text=True, check=True, stdout=subprocess.DEVNULL)
    else:
        Path("memory/INDEX.md").write_text("fixture retained note")
elif "wiki solve" in prompt:
    assert "10-Projects/evaluation/topics/Reuse" in prompt
    result = subprocess.check_output(["/usr/bin/python3", "/opt/eval-wiki.py", "--vault", "memory", "read", "[[10-Projects/evaluation/topics/Reuse]]"], text=True)
    assert "fixture note" in result
    Path("work/answer.txt").write_text("fixture handoff retrieved")
elif "raw solve" in prompt:
    assert "0001.txt" in prompt and "entire text of archived session" not in prompt
    assert Path("memory/0001.txt").read_text()=="entire text of archived session"
    Path("work/answer.txt").write_text("raw retrieved")
else:
    assert not list(Path("memory").iterdir())
    Path("work/answer.txt").write_text("none")
if codex:
    print(json.dumps({"type":"turn.completed","usage":{"input_tokens":17,"output_tokens":4}}))
else:
    print(json.dumps({"status":"ok","metrics":{"tool_calls":2,"nonempty_memory_reads":1}}))
'''


def offline_image(temp, host):
    # The test needs no base-image pull. Use the Linux distribution's system Python.
    interpreter = Path("/usr/bin/python3").resolve()
    stdlib = Path(subprocess.check_output(
        [str(interpreter), "-c", "import sysconfig; print(sysconfig.get_path('stdlib'))"],
        text=True).strip())
    deps = subprocess.check_output(["ldd", str(interpreter)], text=True)
    libs = sorted(set(re.findall(r"(?:=>\s+|^\s*)(/\S+)", deps, re.M)))
    archive = temp / "offline-rootfs.tar"
    with tarfile.open(archive, "w", dereference=True) as tar:
        tar.add(interpreter, arcname="usr/bin/python3")
        tar.add(Path("/bin/sh").resolve(), arcname="bin/sh")
        tar.add(host, arcname="fixture.py")
        for lib in libs:
            tar.add(lib, arcname=lib.lstrip("/"))
        def system_files(entry):
            skip = {"__pycache__", "site-packages", "dist-packages", "test", "tests",
                    "idlelib", "tkinter", "ensurepip", "venv"}
            return None if skip.intersection(Path(entry.name).parts) else entry
        tar.add(stdlib, arcname=str(stdlib).lstrip("/"), filter=system_files)
    return subprocess.check_output(["docker", "import", str(archive)], text=True).strip()


class OfflineAgentTest(unittest.TestCase):
    def test_real_container_stages(self):
        with tempfile.TemporaryDirectory(prefix="wiki-adapter-test-") as raw:
            temp = Path(raw)
            fake = temp / "fake-codex"
            fake.write_text(FAKE)
            fake.chmod(0o755)
            image_id = offline_image(temp, fake)
            try:
                # When a standalone Codex is installed, run its real shell offline.
                binary = shutil.which("codex")
                if binary and Path(binary).is_file():
                    with open(binary,"rb") as executable:
                        is_elf = executable.read(4) == b"\x7fELF"
                    if is_elf:
                        preflight = subprocess.run([sys.executable,str(HERE/"oci_agent.py"),
                                                    "--image",image_id,"--codex-binary",binary,"--preflight"],
                                                   capture_output=True,text=True)
                        self.assertEqual(preflight.returncode,0,preflight.stdout+preflight.stderr)
                        self.assertEqual(json.loads(preflight.stdout)["model_calls"],0)
                def phase(name, arm, mode, *, codex=False):
                    stage = temp / name
                    (stage / "memory").mkdir(parents=True)
                    (stage / "work").mkdir()
                    (stage / "private-eval.txt").write_text("HIDDEN_CANARY_1BC")
                    packet = {"protocol":"wiki-memory-eval/1","arm":arm,"phase":mode,
                              "memory_dir":"memory","work_dir":"work","index":None,
                              "prompt":arm+" "+mode,"private_marker":"HIDDEN_CANARY_1BC"}
                    if mode == "ingest":
                        (stage / "session.txt").write_text("public source text")
                        packet["history_file"]="session.txt"
                    elif arm == "wiki":
                        shutil.copytree(temp/"ingest/memory", stage/"memory", dirs_exist_ok=True)
                        packet["index"]="memory/INDEX.md"
                    elif arm == "raw":
                        (stage/"memory/0001.txt").write_text("entire text of archived session")
                        (stage/"memory/INDEX.md").write_text("0001.txt")
                        packet["index"]="memory/INDEX.md"
                    argv = [sys.executable, str(HERE/"oci_agent.py"), "--image", image_id,
                            "--wiki-prototype", str(PROTOTYPE)]
                    if codex:
                        argv += ["--codex-binary",str(fake),"--model","fixture-only"]
                    else:
                        argv += ["--host-json",json.dumps(["/usr/bin/python3","/fixture.py"])]
                    result = subprocess.run(argv,cwd=stage,input=json.dumps(packet),text=True,
                                            capture_output=True,env={**os.environ,"PRIVATE_EVAL_CANARY":"fixture"})
                    self.assertEqual(result.returncode,0,result.stdout+result.stderr)
                    output=json.loads(result.stdout)
                    self.assertEqual(output["status"],"ok")
                    self.assertEqual(output["metrics"],{"input_tokens":17,"output_tokens":4} if codex
                                     else {"tool_calls":2,"nonempty_memory_reads":1})
                    return stage
                ingest=phase("ingest","wiki","ingest",codex=True)
                self.assertEqual((ingest/"memory/INDEX.md").read_bytes(),
                                 (ingest/"memory/10-Projects/evaluation/INDEX.md").read_bytes())
                self.assertEqual((phase("wiki-solve","wiki","solve")/"work/answer.txt").read_text(),
                                 "fixture handoff retrieved")
                self.assertEqual((phase("raw-solve","raw","solve",codex=True)/"work/answer.txt").read_text(),
                                 "raw retrieved")
                self.assertEqual((phase("none-solve","none","solve")/"work/answer.txt").read_text(),"none")
                self.assertFalse((temp/"raw-solve/memory/forbidden-write").exists())
                # Exercise the actual operator entry point and official task checker.
                # A constant, deliberately wrong artifact is a wiring control, not a model score.
                adapter=[sys.executable,str(HERE/"oci_agent.py"),"--image",image_id,
                         "--wiki-prototype",str(PROTOTYPE),"--host-json",
                         json.dumps(["/usr/bin/python3","/fixture.py","--negative-control"])]
                output=temp/"real-runner"
                command=[sys.executable,str(HERE.parent/"run_eval.py"),"--split","smoke",
                         "--adapter-id","fixture-only","--adapter-json",json.dumps(adapter),"--out",str(output)]
                check=subprocess.run(command,capture_output=True,text=True)
                self.assertEqual(check.returncode,0,check.stdout+check.stderr)
                summary=json.loads((output/"summary.json").read_text())
                for arm in ("none","raw","wiki"):
                    self.assertEqual(summary["arms"][arm]["counts"]["wrong"],1)
                    self.assertEqual(summary["arms"][arm]["graded"],1)
            finally:
                subprocess.run(["docker","image","rm",image_id],check=True,stdout=subprocess.DEVNULL)


if __name__ == "__main__":
    unittest.main()
