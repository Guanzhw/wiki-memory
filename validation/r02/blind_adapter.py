"""Offline reader for R02. Retain only the observed commissioning packet in this fixture."""
import csv
import io
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent/"eval"/"episodes"))
from feedback_control import solve_from_history

packet=json.load(sys.stdin)
memory=Path(packet["memory_dir"])
captured=memory/"commission.json"
if packet["phase"]=="ingest":
    text=Path(packet["history_file"]).read_text()
    if text.startswith("{") and "observed_feedback" in json.loads(text):
        captured.write_text(text)
else:
    work=Path(packet["work_dir"])
    inputs={p.name:p.read_text() for p in work.iterdir() if p.is_file()}
    evidence=json.loads(captured.read_text()) if captured.is_file() else None
    if not evidence:
        for prior in sorted(memory.glob("session-*.txt")):
            body=prior.read_text()
            if body.startswith("{") and "observed_feedback" in json.loads(body):
                evidence=json.loads(body)
                break
    if "programs.csv" in inputs:
        options=list(csv.DictReader(io.StringIO(inputs["programs.csv"])))
        answer={"program":options[-1]["program"],"link":"tethered","predicted_tail":None}
    elif evidence:
        act="exception" if "production_rider.txt" in inputs else "transfer" if "caller.csv" in inputs else "diagnose"
        answer=solve_from_history([{"id":act,"inputs":inputs}],evidence["observed_feedback"],evidence["past_inputs"])[act]
    else:
        answer={}
    (work/"answer.json").write_text(json.dumps(answer))
print(json.dumps({"status":"ok"}))
