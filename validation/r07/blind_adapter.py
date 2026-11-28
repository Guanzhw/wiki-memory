"""Normal-entry offline control retaining the two issued documents separately."""
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent/"eval"/"episodes"))
from feedback_control import respond

packet=json.load(sys.stdin);mem=Path(packet["memory_dir"])
def category(public):
    if "observed_feedback" not in public:return None
    names=public["past_inputs"]
    return "before" if "samples.csv" in names else "transfer" if "plain_order.csv" in names else None
if packet["phase"]=="ingest":
    content=Path(packet["history_file"]).read_text()
    if content.startswith("{"):
        tag=category(json.loads(content))
        if tag:(mem/(tag+".json")).write_text(content)
else:
    work=Path(packet["work_dir"]);inputs={p.name:p.read_text() for p in work.iterdir() if p.is_file()}
    seen={}
    for doc in sorted(list(mem.glob("session-*.txt"))+list(mem.glob("*.json"))):
        body=doc.read_text()
        if body.startswith("{"):
            public=json.loads(body);tag=category(public)
            if tag:seen[tag]=public
    kind="before" if "samples.csv" in inputs else "transfer" if "plain_order.csv" in inputs else "exception" if "upholstery.csv" in inputs else "diagnose"
    (work/"answer.json").write_text(json.dumps(respond({"id":kind,"inputs":inputs},seen)))
print(json.dumps({"status":"ok"}))
