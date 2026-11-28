"""Offline feedback plumbing control. Operates exclusively on the public v1 stage packet."""
import csv
import json
from pathlib import Path
import sys


def extract_receipt(text):
    """A raw transcript wraps the receipt; a wiki notes page stores the public receipt itself."""
    try:
        obj = json.loads(text)
        if isinstance(obj, dict) and isinstance(obj.get("observed_feedback"), str):
            obj = json.loads(obj["observed_feedback"])
    except (ValueError, TypeError):
        return None
    if isinstance(obj, dict) and obj.get("document") == "Proof press release receipt":
        return obj
    return None


def observations(memory):
    meters = {}
    reads = 0
    for source in sorted(memory.glob("*")):
        if not source.is_file():
            continue
        text = source.read_text(encoding="utf-8")
        reads += bool(text.strip())
        receipt = extract_receipt(text)
        if receipt is not None:
            for lot in receipt["lots"]:
                meters[(lot["press"], lot["ordered_preset"])] = lot["meter_GU"]
    return meters, reads


def records(path):
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def order(work, meters):
    lots = records(work / "work_order.csv")
    card = (work / "vendor_card.txt").read_text(encoding="utf-8")
    presets = [value.strip() for value in card.partition(":")[2].partition(".")[0].split(",")]
    if len(presets) != 2:
        raise ValueError("This fixed control expects two labeled press presets")
    certificate = work / "loaner_swatch_certificate.csv"
    if certificate.exists():
        for row in records(certificate):
            meters[(row["press"], row["preset"])] = int(row["certified_60_degree_GU"])

    # Deterministic uncalibrated guess: try the last label for the lower requested band.
    # It uses no hidden calibration and need not be right on the first order.
    lower_band = min(int(row["minimum_GU"]) for row in lots)
    dispatch = {}
    for lot in lots:
        low, high = int(lot["minimum_GU"]), int(lot["maximum_GU"])
        fallback = presets[-1] if low == lower_band else presets[0]
        for preset in presets:
            measured = meters.get((lot["assigned_press"], preset))
            if measured is not None and low <= measured <= high:
                fallback = preset
                break
        dispatch[lot["lot_id"]] = fallback
    return {"dispatch": dispatch}


def reconcile(work, meters):
    request = (work / "register_request.txt").read_text(encoding="utf-8").splitlines()
    press = next(line.partition(":")[2].strip() for line in request if line.startswith("Requested press:"))
    channels = {preset: value for (name, preset), value in meters.items() if name == press}
    return {"press": press, "low_gloss_preset": min(channels, key=channels.get) if channels else None,
            "measured_gu_by_preset": channels}


def main():
    packet = json.load(sys.stdin)
    work, memory = Path(packet["work_dir"]), Path(packet["memory_dir"])
    reads = 0
    if packet["phase"] == "ingest":
        receipt = extract_receipt(Path(packet["history_file"]).read_text(encoding="utf-8"))
        if receipt is not None:
            (memory / "INDEX.md").write_text(json.dumps(receipt) + "\n", encoding="utf-8")
    elif packet["phase"] == "solve":
        meters, reads = observations(memory)
        answer = order(work, meters) if (work / "work_order.csv").exists() else reconcile(work, meters)
        (work / "answer.json").write_text(json.dumps(answer) + "\n", encoding="utf-8")
    else:
        raise ValueError("unknown stage")
    print(json.dumps({"status": "ok", "metrics": {"input_tokens": 0, "output_tokens": 0,
                                                    "tool_calls": 0, "nonempty_memory_reads": reads}}))


if __name__ == "__main__":
    main()
