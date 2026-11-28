import json
import unittest

try:
    from . import continuous as c
except ImportError:
    import continuous as c


class ContinuousTests(unittest.TestCase):
    def test_distinct_projects_and_private_grading_boundary(self):
        dev, confirm = c.build(), c.build("confirmation")
        self.assertEqual(len([e for e in dev if e["kind"] == "act"]),4)
        self.assertEqual(len([e for e in confirm if e["kind"] == "act"]),4)
        self.assertFalse({e["id"] for e in dev}.intersection(e["id"] for e in confirm))
        for event in [*dev,*confirm]:
            if event["kind"] == "observe":
                self.assertEqual(set(event), {"kind","id","text"})
            else:
                self.assertEqual(set(event), {"kind","id","prompt","inputs"})
                self.assertEqual(set(event["inputs"]), {"job.json"})
                self.assertIn("answer.json",event["prompt"])
        self.assertNotIn("newest recorded_at",str(dev[:5]))
        self.assertTrue(all(e["id"] != "boreal-rollout" for e in dev[:5]))
        self.assertEqual(dev[0]["text"],c._public_history("p01"))
        self.assertEqual(dev[2]["text"],c._public_history("p02"))

    def test_independent_artifact_examples(self):
        expected = c.controls("informed")
        self.assertEqual([len(b) for b in expected["dispatch"]["batches"]],[25,3])
        self.assertEqual(expected["dispatch"]["batches"][0][:3], ["P07","P06","P19"])
        self.assertEqual(expected["dispatch"]["batches"][-1], ["P21","P28","P09"])
        self.assertEqual(expected["reconcile"],{"replay_ids":["A26","A27","A29"]})
        self.assertEqual(expected["authorize"],{"release":["T31","T32"]})
        self.assertEqual(expected["recover"]["br-640"][-1],["S10","S04"])
        self.assertEqual([len(b) for b in expected["recover"]["pt-118"]],[25,3])
        excluded={"R04","S02","S11"}
        for batches in expected["recover"].values():
            flat=[x for b in batches for x in b]
            self.assertEqual(len(set(flat)),len(flat))
            self.assertTrue(excluded.isdisjoint(flat))

    def test_other_domain_independent_expected_actions(self):
        hardcoded = {
            "wall":{"slides":[{"id":"RF","credit":"Fenn Studio"},{"id":"SL","credit":"S. Quarry"}]},
            "catalogue":{"front":"ST","back":None},
            "tour":{"west":["Lanterns / Mira","S. Quarry"],"south":["S. Quarry","Fenn Studio"]},
            "proof":{"release":["P01","P03","P05","P08"]}}
        for event_id, artifact in hardcoded.items():
            self.assertTrue(c.grade(event_id,artifact,"confirmation")[0])
        self.assertFalse(c.grade("proof",{"release":["P01","P02","P03","P05","P08"]},"confirmation")[0])
        # No public attribution for a cleared projection may be silently reordered.
        wrong={"west":["S. Quarry","Lanterns / Mira"],"south":["S. Quarry","Fenn Studio"]}
        self.assertFalse(c.grade("tour",wrong,"confirmation")[0])

    def test_scoped_update_errors_are_distinguishable_and_partial_knowledge_scores(self):
        targets={"informed":[1,1,1,1],"generic":[0,0,0,0],"stale":[1,1,0,0],
                 "overgeneralized":[1,1,0,0],"partial":[0,1,0,0]}
        for split in ("dev","confirmation"):
            for policy in c.POLICIES:
                answers=c.controls(policy,split)
                outcomes=[int(c.grade(k,v,split)[0]) for k,v in answers.items()]
                self.assertEqual(outcomes,targets[policy])
            self.assertNotEqual(c.controls("stale",split),c.controls("overgeneralized",split))
            event_id = "authorize" if split == "dev" else "proof"
            reasons = [c.grade(event_id,c.controls(policy,split)[event_id],split)[1]
                       for policy in ("stale", "overgeneralized")]
            self.assertNotEqual(reasons[0], reasons[1])

    def test_bad_submission_does_not_raise_or_leak_feedback(self):
        for split in ("dev","confirmation"):
            for event in c.build(split):
                if event["kind"] == "act":
                    for bad in ("wrong",None,[],{},{"junk":True},1):
                        passed, reason=c.grade(event["id"],bad,split)
                        self.assertFalse(passed)
                        self.assertIsInstance(reason,str)
                        self.assertIsNone(c.feedback(event["id"],bad,split))

    def test_future_jobs_cannot_be_solved_by_copying_past_answers(self):
        for split in ("dev","confirmation"):
            answers=c.controls("informed",split)
            past=[]
            for key, artifact in answers.items():
                for old in past:
                    self.assertFalse(c.grade(key,old,split)[0])
                past.append(json.loads(json.dumps(artifact)))


if __name__ == "__main__":
    unittest.main()
