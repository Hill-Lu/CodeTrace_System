from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

from app.storage.database import Repository
from app.retrieval.embedding_service import embedding_cache_key, embedding_input_hash, pack_vector, unpack_vector
from app.projects.project_service import ProjectService
from app.retrieval.vector_service import VectorService


class EmbeddingResumeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.repository = Repository(self.root / "db.sqlite")
        project = self.root / "project"
        project.mkdir()
        (project / "a.py").write_text("def one():\n    return 1\n", encoding="utf-8")
        self.version = ProjectService(self.repository, self.root / "storage").import_directory(project)

    def tearDown(self):
        self.temp.cleanup()

    def test_cache_round_trip_and_pagination(self):
        rows = self.repository.list_chunks(self.version.version_id)
        row = rows[0]
        input_hash = embedding_input_hash(row)
        key = embedding_cache_key(input_hash, "model", 2)
        self.repository.save_embedding_cache_batch([(key, input_hash, "model", 2, 1, pack_vector([1.0, 0.5]), 2)])
        cached = self.repository.find_cached_embeddings([key])
        self.assertEqual(unpack_vector(cached[key]["vector_data"], cached[key]["vector_length"]), [1.0, 0.5])
        self.assertEqual(self.repository.count_chunks(self.version.version_id), len(rows))
        page = self.repository.list_chunks_page(self.version.version_id, 0, 1)
        self.assertEqual(len(page), 1)
        self.assertEqual(page[0]["chunk_id"], row["chunk_id"])

    def test_cache_key_changes_when_embedding_input_changes(self):
        rows = self.repository.list_chunks(self.version.version_id)
        first = embedding_input_hash(rows[0])
        changed = dict(rows[0])
        changed["relative_path"] = "renamed.py"
        second = embedding_input_hash(changed)
        self.assertNotEqual(first, second)

    def test_stream_index_publishes_searchable_index(self):
        row = self.repository.list_chunks(self.version.version_id)[0]
        service = VectorService(self.root / "storage", self.repository)
        index = service.build_index_stream(
            self.version.version_id,
            iter([(row["chunk_id"], row["chunk_hash"], [1.0, 0.0])]),
            1, "stream-model", 2,
        )
        self.assertEqual(index.chunk_count, 1)
        self.assertTrue(Path(index.index_path).is_file())
        self.assertEqual(service.search(self.version.version_id, [1.0, 0.0], 1, "stream-model", 2)[0].chunk_id,
                         row["chunk_id"])


if __name__ == "__main__":
    unittest.main()
