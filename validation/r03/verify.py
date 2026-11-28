"""Read-only freeze verification. Run without providing evaluator contents to the candidate."""
import hashlib
import importlib
import json
from pathlib import Path
import sys

HERE=Path(__file__).resolve().parent
EVAL=HERE/"eval"
BASE=HERE.parents[1]/"frozen-base"/"wiki-memory"/"eval"
sys.path.insert(0,str(EVAL))
from episodes import run

def sha(data):
    return hashlib.sha256(data).hexdigest()

def tree(root):
    return {p.relative_to(root).as_posix():sha(p.read_bytes()) for p in sorted(root.rglob("*"))
            if p.is_file() and "__pycache__" not in p.parts and p.suffix not in (".pyo",".pyc")}

def compute():
    if not BASE.is_dir():
        raise RuntimeError("missing the repository's frozen v2.1 source tree")
    baseline, files = tree(BASE),tree(EVAL)
    changed=sorted(k for k in files if files[k]!=baseline.get(k))
    if set(changed)!={"episodes/feedback.py","episodes/feedback_control.py","episodes/feedback_legacy.py","episodes/test_feedback.py"} or set(baseline)-set(files):
        raise RuntimeError("unexpected baseline differences")
    assert files["episodes/feedback_legacy.py"]==baseline["episodes/feedback.py"]
    scenarios,counts={},{}
    for name in run.SCENARIOS:
        module=importlib.import_module("episodes."+name)
        events=module.build("confirmation")
        run.validate(events)
        extra=getattr(module,"fingerprint_files",lambda _:[])("confirmation")
        scenarios[name]={"module":files[f"episodes/{name}.py"],"events":sha(run.v1.dump(events).encode()),
                         "extra_sha256":[sha(p.read_bytes()) for p in extra]}
        counts[name]={"events":len(events),"actions":sum(e["kind"]=="act" for e in events)}
    assert sum(c["actions"] for c in counts.values())==13
    return {"version":"v2.1-confirmation-r03","split":"confirmation","scenarios":scenarios,
            "runner":files["episodes/run.py"],"parallel":files["episodes/parallel.py"],"stages":files["run_eval.py"],
            "event_counts":counts,"deliverables":13,"primary":12,"files":files,
            "source_tree":BASE.relative_to(HERE.parents[1]).as_posix(),"base_tree_sha256":sha(run.v1.dump(baseline).encode()),
            "changes_from_base":changed, "extra_files":{name:sha((HERE/name).read_bytes()) for name in
                        ("bind_receipt.py","blind_adapter.py","test_r03.py","verify.py","README.md")}}

if __name__=="__main__":
    encoded=(HERE/"freeze.json").read_bytes()
    if json.loads(encoded)!=compute():
        raise SystemExit("freeze mismatch")
    print(f"R03 verified: {sha(encoded)}; three families, 13 deliverables, 12 primary")
