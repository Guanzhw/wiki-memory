"""Offline preflight positives and negatives with disposable, public plumbing fixtures."""
import hashlib
import importlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from research.holdout import pair


class PreflightTests(unittest.TestCase):
    def test_fresh_form_and_duplicate_form(self):
        original = pair.ROOT / "validation/r07"
        digest = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
        with self.assertRaisesRegex(ValueError, "fresh project"):
            pair.preflight(original / "eval", digest(original / "freeze.json"))
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / "freeze.json"
            form = Path(tmp) / "eval"
            shutil.copytree(original / "eval", form)
            data = json.loads((original / "freeze.json").read_bytes())
            with pair.wave.eval_imports(form):
                for name, fp in data["scenarios"].items():
                    rel = "episodes/" + name + ".py"
                    module = form / rel
                    with module.open("a") as f:
                        f.write('\n_public_build = build\ndef build(split):\n'
                                '    return [{"kind":"observe","id":"smoke","text":"Public plumbing test"}] + _public_build(split)\n')
                    obj = importlib.reload(importlib.import_module("episodes." + name))
                    data["files"][rel] = fp["module"] = digest(module)
                    raw = importlib.import_module("run_eval").dump(obj.build("confirmation"))
                    fp["events"] = hashlib.sha256(raw.encode()).hexdigest()
            manifest.write_text(json.dumps(data))
            self.assertEqual(pair.preflight(form, digest(manifest)).name, "adapter.py")
            with self.assertRaisesRegex(ValueError, "commitment"):
                pair.preflight(form, "0" * 64)
