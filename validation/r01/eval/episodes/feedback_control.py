"""Independent reference reader. Only receives candidate-visible packets and the issued receipt."""
import csv
import io
import json
from collections import defaultdict


def parse(text):
    return list(csv.DictReader(io.StringIO(text)))


def solve_from_history(events, issued, ignore_addendum=False):
    meter = json.loads(issued)
    routes = {"console":None, "cradle":None}
    lines = {}
    if "lines" in meter:
        routes[meter["route"]] = meter["handoff_cents"]
        lines = {item["reel"]:item["archive_cents"] for item in meter["lines"]}
    audit = {"source_id":meter["source_id"],"reel_cents":lines,"route_evidence":routes}
    if not lines:
        return {"transfer":{}, "exception":{}, "diagnose":audit}
    first, second = meter["lines"]
    def blocks(mib):
        whole, rem = divmod(mib,64)
        return whole + bool(rem)
    b1, b2 = [blocks(row["served_MiB"]) for row in (first,second)]
    slope, remainder = divmod(second["archive_cents"] - first["archive_cents"], b2 - b1)
    assert not remainder
    intercept = first["archive_cents"] - b1*slope
    answer = {"diagnose":audit}
    for event in events:
        if event["id"] not in ("transfer","exception"):
            continue
        inputs = event["inputs"]
        beneficiaries = set()
        if "claims.csv" in inputs and not ignore_addendum:
            beneficiaries = {r["ticket"] for r in parse(inputs["claims.csv"])
                             if (r["centre"],r["authorization"]) == ("civic","A-6")}
        live = defaultdict(list)
        for extent in parse(inputs["retrievals.csv"]):
            if extent["state"] == "served":
                live[extent["ticket"],extent["reel"]].append(int(extent["MiB"]))
        totals, block_counts = defaultdict(int), defaultdict(int)
        for (ticket,reel), amounts in live.items():
            n = blocks(sum(amounts))
            totals[ticket] += intercept + n*slope
            block_counts[ticket] += n
        for ticket in beneficiaries:
            totals[ticket] -= slope * min(block_counts[ticket],2)
        answer[event["id"]] = {"subtotals":dict(totals)}
    return answer


def control(policy, events, issue):
    if policy not in ("informed","stale","repaired","lucky"):
        raise ValueError(policy)
    # Cold-start diagnostic only: known-oracle subject gets the exact forecast.
    # After submission, every scored positive control uses the real visible invoice.
    order = {"cart":"Lintel","route":"cradle","forecast_cents":None}
    issued = issue(order)
    if policy != "repaired":
        order["forecast_cents"] = json.loads(issued)["total_cents"]
    return {"before":order, **(dict.fromkeys(("transfer","exception","diagnose"),{})
                                if policy == "lucky" else solve_from_history(events, issued, policy == "stale"))}
