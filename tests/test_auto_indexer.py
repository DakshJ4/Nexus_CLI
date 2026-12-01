import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from nexus.indexer.exclusions import is_ignored_path, normalize_rel_path
from nexus.indexer.manifest import IndexingManifest
from nexus.indexer.models import ChunkInfo, FileIndexRecord, FileStatus, Priority
from nexus.indexer.parser import compute_content_hash, detect_language, parse_and_chunk
from nexus.indexer.queue import PriorityIndexingQueue
from nexus.indexer.service import AutoIndexer


class TestAutoIndexerManifest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / ".nexus" / "indexer.db"
        self.manifest = IndexingManifest(self.db_path)

    def tearDown(self):
        self.manifest.close()
        self.temp_dir.cleanup()

    def test_upsert_and_get_file(self):
        rec = FileIndexRecord(
            project_id="test_proj",
            file_path="main.py",
            content_hash="hash123",
            language="python",
            status=FileStatus.PENDING,
        )
        self.manifest.upsert_file_record(rec)

        fetched = self.manifest.get_file("main.py")
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched.file_path, "main.py")
        self.assertEqual(fetched.content_hash, "hash123")
        self.assertEqual(fetched.status, FileStatus.PENDING)

    def test_record_chunks_and_delete(self):
        rec = FileIndexRecord(
            project_id="test_proj",
            file_path="utils.py",
            content_hash="h1",
            language="python",
        )
        self.manifest.upsert_file_record(rec)

        chunks = [
            ChunkInfo("cid_1", "utils.py", 0, "chash_1", "def foo(): pass"),
            ChunkInfo("cid_2", "utils.py", 1, "chash_2", "def bar(): pass"),
        ]
        self.manifest.record_indexed_chunks(
            file_path="utils.py",
            content_hash="h1",
            chunks_to_add=chunks,
            chunk_ids_to_remove=[],
            project_id="test_proj",
            language="python",
        )

        stored_chunks = self.manifest.get_chunks_for_file("utils.py")
        self.assertEqual(len(stored_chunks), 2)
        self.assertEqual(stored_chunks[0][0], "cid_1")

        # Update file: remove cid_2, add cid_3
        new_chunks = [ChunkInfo("cid_3", "utils.py", 1, "chash_3", "def baz(): pass")]
        self.manifest.record_indexed_chunks(
            file_path="utils.py",
            content_hash="h2",
            chunks_to_add=new_chunks,
            chunk_ids_to_remove=["cid_2"],
            project_id="test_proj",
            language="python",
        )

        updated_chunks = self.manifest.get_chunks_for_file("utils.py")
        self.assertEqual(len(updated_chunks), 2)
        ids = [c[0] for c in updated_chunks]
        self.assertIn("cid_1", ids)
        self.assertIn("cid_3", ids)
        self.assertNotIn("cid_2", ids)

        # Delete file record
        deleted_ids = self.manifest.delete_file_record("utils.py")
        self.assertEqual(set(deleted_ids), {"cid_1", "cid_3"})
        self.assertIsNone(self.manifest.get_file("utils.py"))

    def test_recover_crashed_states(self):
        rec = FileIndexRecord(
            project_id="test_proj",
            file_path="crashed.py",
            content_hash="hash_crash",
            status=FileStatus.PROCESSING,
        )
        self.manifest.upsert_file_record(rec)

        recovered = self.manifest.recover_crashed_states()
        self.assertEqual(recovered, 1)

        fetched = self.manifest.get_file("crashed.py")
        self.assertEqual(fetched.status, FileStatus.PENDING)


class TestParserAndChunking(unittest.TestCase):
    def test_language_detection(self):
        self.assertEqual(detect_language("script.py"), "python")
        self.assertEqual(detect_language("app.ts"), "ts")
        self.assertEqual(detect_language("README.md"), "markdown")
        self.assertEqual(detect_language("index.html"), "html")
        self.assertEqual(detect_language("unknown.xyz"), "text")

    def test_deterministic_hashing_and_chunking(self):
        code = "def add(a, b):\n    return a + b\n\ndef sub(a, b):\n    return a - b\n"
        lang, chunks = parse_and_chunk("math.py", code, "test_proj")

        self.assertEqual(lang, "python")
        self.assertTrue(len(chunks) >= 1)

        # Repeat on same content produces identical chunk IDs and hashes
        _, chunks2 = parse_and_chunk("math.py", code, "test_proj")
        self.assertEqual([c.chunk_id for c in chunks], [c.chunk_id for c in chunks2])
        self.assertEqual([c.chunk_hash for c in chunks], [c.chunk_hash for c in chunks2])


class TestExclusions(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temp_dir.name).resolve()

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_ignored_directories(self):
        self.assertTrue(is_ignored_path(self.workspace / ".git" / "config", self.workspace))
        self.assertTrue(is_ignored_path(self.workspace / ".venv" / "lib.py", self.workspace))
        self.assertTrue(is_ignored_path(self.workspace / "node_modules" / "pkg", self.workspace))
        self.assertTrue(is_ignored_path(self.workspace / ".nexus" / "indexer.db", self.workspace))
        self.assertTrue(is_ignored_path(self.workspace / "__pycache__" / "file.pyc", self.workspace))

    def test_allowed_source_file(self):
        source = self.workspace / "src" / "main.py"
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text("print('hello')", encoding="utf-8")
        self.assertFalse(is_ignored_path(source, self.workspace))

    def test_secrets_and_binary_exclusion(self):
        secret = self.workspace / ".env"
        secret.write_text("API_KEY=12345", encoding="utf-8")
        self.assertTrue(is_ignored_path(secret, self.workspace))

        binary = self.workspace / "data.bin"
        binary.write_bytes(b"\x00\x01\x02\x03")
        self.assertTrue(is_ignored_path(binary, self.workspace))


class TestPriorityQueue(unittest.TestCase):
    def test_priority_ordering_and_deduplication(self):
        queue = PriorityIndexingQueue()
        queue.enqueue("normal.py", Priority.P2)
        queue.enqueue("critical.py", Priority.P0)
        queue.enqueue("high.py", Priority.P1)

        # P0 should pop first
        item1 = queue.pop(timeout=0.1)
        self.assertIsNotNone(item1)
        self.assertEqual(item1[0], "critical.py")
        self.assertEqual(item1[1], Priority.P0)

        # P1 should pop next
        item2 = queue.pop(timeout=0.1)
        self.assertIsNotNone(item2)
        self.assertEqual(item2[0], "high.py")

        # P2 pops last
        item3 = queue.pop(timeout=0.1)
        self.assertIsNotNone(item3)
        self.assertEqual(item3[0], "normal.py")

    def test_priority_upgrading(self):
        queue = PriorityIndexingQueue()
        queue.enqueue("file.py", Priority.P2)
        # Upgrade to P0
        queue.enqueue("file.py", Priority.P0)

        item = queue.pop(timeout=0.1)
        self.assertIsNotNone(item)
        self.assertEqual(item[0], "file.py")
        self.assertEqual(item[1], Priority.P0)

        # Second item should be empty
        item2 = queue.pop(timeout=0.05)
        self.assertIsNone(item2)


class TestIncrementalAutoIndexer(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temp_dir.name).resolve()

        # Create sample files
        (self.workspace / "a.py").write_text("def a(): return 1\n", encoding="utf-8")
        (self.workspace / "b.py").write_text("def b(): return 2\n", encoding="utf-8")

        self.mock_store = MagicMock()
        self.mock_store.upsert_chunks.return_value = 1
        self.mock_store.delete_chunks.return_value = 1

        # Initialize AutoIndexer with mocked vector store and disabled background threads
        self.indexer = AutoIndexer(
            workspace_root=self.workspace,
            enable_watcher=False,
            enable_chrono=False,
            num_workers=0,
            vector_store=self.mock_store,
        )

    def tearDown(self):
        self.indexer.shutdown()
        self.temp_dir.cleanup()

    def test_initial_indexing(self):
        success = self.indexer.index_file("a.py", Priority.P1)
        self.assertTrue(success)
        rec = self.indexer.manifest.get_file("a.py")
        self.assertIsNotNone(rec)
        self.assertEqual(rec.status, FileStatus.INDEXED)
        self.mock_store.upsert_chunks.assert_called_once()

    def test_unchanged_file_skipping(self):
        self.indexer.index_file("a.py", Priority.P1)
        self.mock_store.upsert_chunks.reset_mock()

        # Re-indexing same unchanged file should skip chunk embedding
        self.indexer.index_file("a.py", Priority.P1)
        self.mock_store.upsert_chunks.assert_not_called()

    def test_single_file_modification(self):
        self.indexer.index_file("a.py", Priority.P1)
        self.mock_store.upsert_chunks.reset_mock()

        # Modify file
        (self.workspace / "a.py").write_text("def a(): return 999\n", encoding="utf-8")
        self.indexer.index_file("a.py", Priority.P1)

        # Upsert should be called for the new/changed chunk
        self.mock_store.upsert_chunks.assert_called_once()

    def test_file_deletion(self):
        self.indexer.index_file("a.py", Priority.P1)
        (self.workspace / "a.py").unlink()

        self.indexer.remove_file("a.py")
        self.assertIsNone(self.indexer.manifest.get_file("a.py"))
        self.mock_store.delete_chunks.assert_called()

    def test_reconciliation(self):
        self.indexer.index_file("a.py", Priority.P1)
        # Create untracked file
        (self.workspace / "c.py").write_text("def c(): return 3\n", encoding="utf-8")

        res = self.indexer.reconcile()
        self.assertEqual(res["added"], 2)  # b.py and c.py

        rec_c = self.indexer.manifest.get_file("c.py")
        self.assertIsNotNone(rec_c)
        self.assertEqual(rec_c.status, FileStatus.PENDING)


if __name__ == "__main__":
    unittest.main()
