from __future__ import annotations

import re
import sqlite3
import unittest
from pathlib import Path

from app.database import SCHEMA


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


if __name__ == "__main__":
    unittest.main()
