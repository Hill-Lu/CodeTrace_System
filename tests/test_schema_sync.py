from __future__ import annotations

import re
import sqlite3
import tempfile
import unittest
from pathlib import Path

from app.storage.database import Repository, SCHEMA
from app.models import FIXED_LINE_CHUNK_MODE, STRUCTURED_CHUNK_MODE


def _schema_snapshot(script: str) -> dict[tuple[str, str], str]:
    connection = sqlite3.connect(":memory:")
    try:
        connection.executescript(script)
        rows = connection.execute(
            "SELECT type, name, sql FROM sqlite_master "
            "WHERE type IN ('table', 'index') "
            "AND name NOT LIKE 'sqlite_%' AND sql IS NOT NULL"
        )
        return {
            (kind, name): re.sub(r"\s+", "", sql).lower()
            for kind, name, sql in rows
        }
    finally:
        connection.close()


class SchemaDocumentationTests(unittest.TestCase):
    def test_documented_schema_matches_runtime_schema(self):
        documented = Path("docs/schema.sql").read_text(encoding="utf-8")
        self.assertEqual(_schema_snapshot(documented), _schema_snapshot(SCHEMA))

    def test_legacy_chunk_modes_are_migrated_without_losing_rows(self):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as directory:
            database = Path(directory) / "legacy.sqlite3"
            legacy_schema = SCHEMA.replace(
                "('结构化分块','固定行分块')", "('ast','fixed')"
            )
            connection = sqlite3.connect(database)
            try:
                connection.executescript(legacy_schema)
                connection.execute(
                    "INSERT INTO projects VALUES ('p','demo','directory','src','now','now','v')"
                )
                connection.execute(
                    "INSERT INTO project_versions VALUES "
                    "('v','p',1,'directory','src','src','hash','ready',NULL,'now')"
                )
                connection.execute(
                    "INSERT INTO files VALUES "
                    "('f','v','a.py','a.py','python','.py',1,'hash','utf-8','parsed',NULL)"
                )
                connection.executemany(
                    "INSERT INTO code_chunks VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    [
                        ("c1", "f", 0, "function", "run", None, 1, 1, 0, 0,
                         "def run(): pass", "h1", "ast", "now"),
                        ("c2", "f", 1, "fallback", None, None, 2, 2, 0, 0,
                         "broken", "h2", "fixed", "now"),
                    ],
                )
                connection.execute(
                    "INSERT INTO vector_indexes VALUES "
                    "('i','v','model',1,'index',2,'ready',NULL,'now',1)"
                )
                connection.execute(
                    "INSERT INTO embeddings VALUES ('e','i','c1','h1',0,1,'now')"
                )
                connection.execute(
                    "INSERT INTO symbol_relations VALUES "
                    "('r','v','c1','calls','fallback','c2',1.0,'now')"
                )
                connection.commit()
            finally:
                connection.close()

            repository = Repository(database)
            with repository.connection() as connection:
                modes = [row[0] for row in connection.execute(
                    "SELECT parse_mode FROM code_chunks ORDER BY chunk_index"
                )]
                table_sql = connection.execute(
                    "SELECT sql FROM sqlite_master WHERE type='table' AND name='code_chunks'"
                ).fetchone()[0]
                violations = connection.execute("PRAGMA foreign_key_check").fetchall()
                embedding_count = connection.execute(
                    "SELECT COUNT(*) FROM embeddings WHERE chunk_id='c1'"
                ).fetchone()[0]
                relation_count = connection.execute(
                    "SELECT COUNT(*) FROM symbol_relations "
                    "WHERE source_chunk_id='c1' AND target_chunk_id='c2'"
                ).fetchone()[0]

            self.assertEqual(modes, [STRUCTURED_CHUNK_MODE, FIXED_LINE_CHUNK_MODE])
            self.assertIn(STRUCTURED_CHUNK_MODE, table_sql)
            self.assertIn(FIXED_LINE_CHUNK_MODE, table_sql)
            self.assertEqual(violations, [])
            self.assertEqual(embedding_count, 1)
            self.assertEqual(relation_count, 1)


if __name__ == "__main__":
    unittest.main()
