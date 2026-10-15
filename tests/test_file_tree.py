from pathlib import Path
import tempfile
import unittest

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QTreeWidgetItem

from main import CompactFileTree


class FileTreeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root_path = Path(self.temp.name)
        self.tree = CompactFileTree()
        self.addCleanup(self.tree.close)
        self.root = self.add_item(None, self.root_path)
        self.app = self.add_item(self.root, self.root_path / "app", directory=True)
        self.main = self.add_item(self.app, self.root_path / "app" / "main.py")
        self.docs = self.add_item(self.root, self.root_path / "docs", directory=True)
        self.readme = self.add_item(self.docs, self.root_path / "docs" / "README.md")
        self.root.setExpanded(True)
        self.docs.setExpanded(True)

    def add_item(self, parent, path, directory=False):
        if directory:
            path.mkdir(exist_ok=True)
        elif parent is not None:
            path.write_text("", encoding="utf-8")
        item = QTreeWidgetItem([path.name])
        item.setData(0, Qt.ItemDataRole.UserRole, str(path))
        if parent is None:
            self.tree.addTopLevelItem(item)
        else:
            parent.addChild(item)
        return item

    def test_filter_restores_original_expansion_after_multiple_queries(self):
        self.tree.filter_paths("APP\\MAIN")
        self.assertTrue(self.app.isExpanded())
        self.assertFalse(self.main.isHidden())
        self.assertTrue(self.docs.isHidden())
        self.tree.filter_paths("readme")
        self.assertTrue(self.app.isHidden())
        self.assertFalse(self.readme.isHidden())
        self.tree.collapseAll()
        self.tree.filter_paths("")
        self.assertTrue(self.root.isExpanded())
        self.assertFalse(self.app.isExpanded())
        self.assertTrue(self.docs.isExpanded())
        self.assertTrue(all(not item.isHidden() for item in self.tree.items()))

    def test_enter_opens_match_and_escape_clears_filter(self):
        field = QLineEdit()
        self.addCleanup(field.close)
        field.installEventFilter(self.tree)
        field.textChanged.connect(self.tree.filter_paths)
        field.returnPressed.connect(self.tree.open_match)
        activated = []
        self.tree.itemActivated.connect(lambda item, column: activated.append(item))
        field.setText("main.py")
        QTest.keyClick(field, Qt.Key.Key_Return)
        self.assertEqual(activated, [self.main])
        QTest.keyClick(field, Qt.Key.Key_Escape)
        self.assertEqual(field.text(), "")
        self.assertTrue(self.docs.isExpanded())

    def test_no_match_does_not_open_hidden_selection(self):
        self.tree.setCurrentItem(self.main)
        activated = []
        self.tree.itemActivated.connect(lambda item, column: activated.append(item))
        self.tree.filter_paths("missing")
        self.tree.open_match()
        self.assertEqual(activated, [])
        self.tree.filter_paths("")
        self.assertFalse(self.root.isHidden())
        self.assertTrue(self.tree.isHeaderHidden())


if __name__ == "__main__":
    unittest.main()
