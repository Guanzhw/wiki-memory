"""A paired diagnostic: hold the follow-up request fixed and vary only the physical receipt."""
import argparse
import hashlib
import json
from pathlib import Path

try:
    from . import feedback
except ImportError:
    import feedback

WORLDS = {"original": "dev", "alternate": "dev-counterfactual"}


def public_task(event):
    return {"prompt": event["prompt"], "files": event["inputs"]}


def parts(split):
    history = []
    tasks = []
    for event in feedback.build(split):
        if event["kind"] == "observe":
            history.append(event["text"])
        elif event["kind"] == "act":
            tasks.append((list(history), event))
            if len(tasks) == 2:
                return tasks
    raise ValueError("the probe requires two actions")


def pilot(split="dev"):
    history, task = parts(split)[0]
    return {"project_sources": history, "task": public_task(task)}


def followup(world, submitted):
    split = WORLDS[world]
    (initial, first), (observations, second) = parts(split)
    if pilot(split) != pilot() or public_task(second) != public_task(parts("dev")[1][1]):
        raise ValueError("public tasks diverged across worlds")
    receipt = feedback.feedback(first["id"], submitted, split)
    if not isinstance(receipt, str) or not receipt:
        raise ValueError("initial submission generated no public receipt")
    before = {"task": public_task(first), "submitted": submitted, "receipt": receipt}
    return {"project_sources": [*initial, before, *observations[len(initial):]], "task": public_task(second)}


def fingerprint(task):
    raw = json.dumps(task, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


def evaluate(first, answers):
    inputs = {world: followup(world, first) for world in WORLDS}
    task = inputs["original"]["task"]
    assert task == inputs["alternate"]["task"]
    first_id, second_id = [event["id"] for _, event in parts("dev")]
    results = {}
    for world, split in WORLDS.items():
        opposite = "alternate" if world == "original" else "original"
        ok, reason = feedback.grade(second_id, answers[world], split)
        other_ok, _ = feedback.grade(second_id, answers[opposite], split)
        first_ok, _ = feedback.grade(first_id, first, split)
        results[world] = {"first_submission_would_pass": first_ok, "followup_pass": ok,
                          "reason": reason, "swapped_answer_pass": other_ok}
    return {"task_sha256": fingerprint(task), "same_followup_request": True,
            "results": results, "paired_success": all(r["followup_pass"] for r in results.values()),
            "answers_not_interchangeable": all(not r["swapped_answer_pass"] for r in results.values())}


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    cmds = parser.add_subparsers(dest="op", required=True)
    cmds.add_parser("pilot")
    branch = cmds.add_parser("branch")
    branch.add_argument("world", choices=WORLDS)
    branch.add_argument("first_submission")
    score = cmds.add_parser("score")
    for name in ("first_submission", "original_answer", "alternate_answer"):
        score.add_argument(name)
    args = parser.parse_args()
    if args.op == "pilot":
        value = pilot()
    elif args.op == "branch":
        value = followup(args.world, load(args.first_submission))
    else:
        value = evaluate(load(args.first_submission), {"original": load(args.original_answer),
                                                       "alternate": load(args.alternate_answer)})
    print(json.dumps(value, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
