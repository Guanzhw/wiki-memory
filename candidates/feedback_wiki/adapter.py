"""V2. A submitted artifact with a nonempty outside response also gets topic maintenance."""

from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import sys


V1 = Path(__file__).resolve().parent.parent / "source_wiki"
# V1 has a fixed module-level Archive constructor. Load its entry point privately so
# the alternative policy never changes another import of V1 in the same process.
sys.path.insert(0, str(V1))
spec = spec_from_file_location("_source_wiki_entry_for_feedback", V1 / "adapter.py")
entry = module_from_spec(spec)
spec.loader.exec_module(entry)


class FeedbackArchive(entry.Archive):
    def __init__(self, memory, data, indexes=("INDEX.md",)):
        super().__init__(memory, data, indexes)
        if self.kind == "own_submission":
            feedback = json.loads(data).get("observed_feedback")
            if isinstance(feedback, str) and feedback.strip():
                # V1 archives all kinds and performs maintenance for all but own_submission.
                self.kind = "own_submission_with_feedback"

    def receipt(self):
        record = super().receipt()
        if self.kind == "own_submission_with_feedback":
            record.update(kind="own_submission", maintenance_trigger="observed_feedback")
        return record


entry.Archive = FeedbackArchive
candidate = entry.candidate
run = entry.run


if __name__ == "__main__":
    raise SystemExit(entry.main())
