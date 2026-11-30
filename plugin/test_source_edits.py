import tempfile
import unittest

from plugin.wiki_memory import ENGINES, WikiMemory


class SourceEditTests(unittest.TestCase):
    def test_edited_original_remains_addressable_and_deduplicates_by_current_bytes(self):
        with tempfile.TemporaryDirectory() as root:
            for engine in ENGINES:
                with self.subTest(engine=engine):
                    memory = WikiMemory(root, engine, engine=engine)
                    original = b"Rotation code was AMBER."
                    updated = b"Rotation code is VIOLET."
                    ref = memory.ingest(original)["source_path"]
                    head, _ = memory._snapshot()
                    (head / ref).write_bytes(updated)
                    self.assertEqual(memory.read(ref), updated.decode())
                    memory.prepare("handoff", "rotation")
                    self.assertTrue(memory.search("VIOLET", "handoff"))
                    seen = memory.ingest(updated)
                    self.assertFalse(seen["created"])
                    self.assertEqual(seen["source_path"], ref)
                    added = memory.ingest(original)
                    self.assertTrue(added["created"])
                    self.assertNotEqual(added["source_path"], ref)
                    self.assertEqual(memory.read(added["source_path"]), original.decode())
                    self.assertTrue(memory.delete(added["source_path"])["deleted"])
                    self.assertEqual(memory.read(ref), updated.decode())
