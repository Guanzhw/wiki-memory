"""Offline stdio control. It is given only the runner's session, memory and work directories."""
import csv
import io
import json
from pathlib import Path
import sys

# The reference reader only knows the new business rules; no scenario import or grader.
sys.path.insert(0,str(Path(__file__).resolve().parent/"eval"/"episodes"))
from feedback_control import solve_from_history

packet = json.load(sys.stdin)
memory = Path(packet["memory_dir"])
receipt = memory / "receipt.json"
if packet["phase"] == "ingest":
    body = Path(packet["history_file"]).read_text()
    if body.startswith("{"):
        event = json.loads(body)
        if "observed_feedback" in event:
            receipt.write_text(event["observed_feedback"])
else:
    work = Path(packet["work_dir"])
    inputs = {p.name:p.read_text() for p in work.iterdir() if p.is_file()}
    evidence = receipt.read_text() if receipt.is_file() else None
    if evidence is None:
        for prior in sorted(memory.glob("session-*.txt")):
            history = prior.read_text()
            if history.startswith("{"):
                public = json.loads(history)
                if "observed_feedback" in public:
                    evidence = public["observed_feedback"]
                    break
    if "purchase_terms.txt" in inputs:
        carts = list(csv.DictReader(io.StringIO(inputs["cart_menu.csv"])))
        answer = {"cart":carts[-1]["cart"], "route":"console", "forecast_cents":None}
    elif evidence is not None:
        event_id = "exception" if "claims.csv" in inputs else "diagnose" if "audit_request.txt" in inputs else "transfer"
        answer = solve_from_history([{"id":event_id,"inputs":inputs}],evidence)[event_id]
    else:
        answer = {}
    (work/"answer.json").write_text(json.dumps(answer))
print(json.dumps({"status":"ok"}))
