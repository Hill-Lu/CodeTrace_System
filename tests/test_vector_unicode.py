import tempfile
import unittest
from pathlib import Path

from app.storage.database import Repository
from app.models import EmbeddingResult
from app.projects.project_service import ProjectService
from app.retrieval.vector_service import VectorService


class UnicodeVectorTests(unittest.TestCase):
    def check_roundtrip(self, streaming):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / '中文用户' / '带 空格 é 的目录'
            project = root / '项目'
            project.mkdir(parents=True)
            (project / 'demo.py').write_text('def hello():\n    return 1\n', encoding='utf-8')
            repo = Repository(root / 'data.sqlite3')
            version = ProjectService(repo, root / 'storage').import_directory(project)
            rows = repo.list_chunks(version.version_id)
            embeddings = [EmbeddingResult(r['chunk_id'], r['chunk_hash'], [1.0, 0.0], 'test', 2) for r in rows]
            service = VectorService(root / 'storage', repo)
            if streaming:
                result = service.build_index_stream(version.version_id,
                    ((e.chunk_id, e.chunk_hash, e.vector) for e in embeddings), len(embeddings), 'test', 2)
            else:
                result = service.build_index(version.version_id, embeddings, 'test', 2)
            self.assertEqual(Path(result.index_path).suffix, '.faiss')
            self.assertTrue(Path(result.index_path).is_file())
            reopened = VectorService(root / 'storage', Repository(root / 'data.sqlite3'))
            hits = reopened.search(version.version_id, [1.0, 0.0], model='test', dimensions=2)
            self.assertTrue(hits)
            self.assertIn(hits[0].chunk_id, [e.chunk_id for e in embeddings])
            self.assertAlmostEqual(hits[0].score, 1.0, places=5)
            self.assertFalse(list((root / 'storage').rglob('*.tmp.faiss')))

    def test_batch_build_and_reopened_search_in_unicode_directory(self):
        self.check_roundtrip(False)

    def test_stream_build_and_reopened_search_in_unicode_directory(self):
        self.check_roundtrip(True)
