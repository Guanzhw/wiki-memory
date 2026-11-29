import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from integrations.bridge import project_key


BRIDGE = Path(__file__).with_name("bridge.py")


class HostBridgeTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.env = dict(os.environ, WIKI_MEMORY_STORE=str(self.root / "memory"), WIKI_MEMORY_PROJECT="")
        self.project = self.root / "project with spaces"
        self.project.mkdir()

    def call(self, directory, *requests, **overrides):
        data = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in requests)
        child = subprocess.run([sys.executable, "-B", str(BRIDGE), "--project-dir", str(directory)],
                               input=data, encoding="utf-8", capture_output=True, check=True,
                               env={**self.env, **overrides})
        return [json.loads(line) for line in child.stdout.splitlines()]

    def test_projects_cross_process_and_pinned_views(self):
        subprocess.run(["git", "init", "-q", str(self.project)], check=True)
        subdir = self.project / "src"
        subdir.mkdir()
        first = self.call(self.project, {"op": "ingest", "source": "测试端口是 8317。"})[0]
        self.assertTrue(first["ok"])
        prepared = self.call(subdir, {"op": "prepare", "session": "pi:one", "prompt": "当前端口？"})[0]
        self.assertIn("8317", prepared["result"]["index"])
        self.assertNotIn(str(self.root), json.dumps(prepared, ensure_ascii=False))
        self.call(subdir, {"op": "ingest", "source": "新的端口是 8461。"})
        old, latest = self.call(self.project,
            {"op": "search", "query": "8461", "session": "pi:one"}, {"op": "search", "query": "8461"})
        self.assertEqual(old["result"], [])
        self.assertTrue(latest["result"])
        other = self.root / "other"
        other.mkdir()
        self.assertEqual(self.call(other, {"op": "search", "query": "8317"})[0]["result"], [])

    def test_linked_git_worktrees_share_memory(self):
        subprocess.run(["git", "init", "-q", str(self.project)], check=True)
        subprocess.run(["git", "-C", str(self.project), "-c", "user.name=Fixture",
                        "-c", "user.email=fixture@example.invalid", "commit", "--allow-empty",
                        "-qm", "fixture"], check=True)
        linked = self.root / "worktree"
        subprocess.run(["git", "-C", str(self.project), "worktree", "add", "--quiet",
                        "--detach", str(linked)], check=True)
        with patch.dict(os.environ, {"WIKI_MEMORY_PROJECT": ""}):
            self.assertEqual(project_key(linked), project_key(self.project))

    def test_explicit_key_across_unversioned_projects(self):
        sibling = self.root / "independent"
        sibling.mkdir()
        env = {"WIKI_MEMORY_PROJECT": "shared-demo"}
        self.call(self.project, {"op": "ingest", "source": "跨宿主通用"}, **env)
        error, malformed, hits = self.call(sibling, {"op": "not-a-tool"}, {"op": "search", "query": 42},
                                {"op": "search", "query": "跨宿主"}, **env)
        self.assertFalse(error["ok"])
        self.assertFalse(malformed["ok"])
        self.assertTrue(hits["result"])


if __name__ == "__main__":
    unittest.main()
