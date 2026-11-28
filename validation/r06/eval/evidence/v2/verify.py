"""Re-score the actual synthetic submissions. No model requests."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent.parent))
from episodes import receipt_probe
from interleave import track


def read(name):
    return json.loads((HERE / name).read_text(encoding="utf-8"))


def main():
    actual = receipt_probe.evaluate(read("pilot.json"), {"original": read("order-a.json"),
                                                       "alternate": read("order-b.json")})
    if actual != read("receipt-result.json"):
        raise ValueError("receipt calibration no longer matches its frozen result")
    samples = read("interleave/reader-exchange.json")
    counter = iter(samples)
    def replay(packet):
        saved = next(counter)
        if packet["messages"] != saved["request_messages"]:
            raise ValueError("interleaved participant observations changed")
        return saved["submitted_operation"]
    with TemporaryDirectory() as tmp:
        result = track.run(Path(tmp) / "episode", "both", "targeted", 1, replay)
    original = read("interleave/result.json")
    for field in ("status", "artifact_correct", "notification_contract", "a_notices",
                  "a_nonempty_reads", "a_read_current_routing", "requests"):
        if original[field] != result[field]:
            raise ValueError("interleave replay diverged: "+field)
    if next(counter,None) is not None:
        raise ValueError("not all captured responses consumed")
    print("Receipt contrast: both original assignments pass, both crossed assignments fail."
          if actual["paired_success"] and actual["answers_not_interchangeable"] else str(actual))
    print("Interleave: four identical public requests reverified, final artifact and notice contract pass.")


if __name__ == "__main__":
    main()
