from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from textual.widgets import DataTable, Input, Static

from pseverything.ui import PSEverythingApp


class TextualUiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory(prefix="pse_ui_")
        self.root = Path(self.tempdir.name) / "tree"
        self.root.mkdir()
        for index in range(12):
            payload = b"x" * (1024 * (index + 1))
            (self.root / f"file_{index:02d}.bin").write_bytes(payload)
        (self.root / "notes.txt").write_text("hello world", encoding="utf-8")
        folder = self.root / "folder"
        folder.mkdir()
        (folder / "inner.py").write_text("print('hi')", encoding="utf-8")

    async def asyncTearDown(self) -> None:
        self.tempdir.cleanup()

    async def test_layout_navigation_focus_and_modals(self) -> None:
        for size in ((80, 24), (100, 30), (140, 40)):
            app = PSEverythingApp([self.root], Path(self.tempdir.name) / f"store_{size[0]}")
            async with app.run_test(size=size) as pilot:
                for _ in range(20):
                    await pilot.pause(0.2)
                    table = app.query_one("#results", DataTable)
                    if table.row_count > 0:
                        break
                if table.row_count == 0:
                    app.refresh_results(force=True)
                    await pilot.pause(0.2)
                table = app.query_one("#results", DataTable)
                search = app.query_one("#search", Input)
                status = app.query_one("#status", Static)
                preview = app.query_one("#preview", Static)

                self.assertTrue(table.has_focus)
                self.assertGreater(table.row_count, 0)
                self.assertIn("indexed:", str(status.content))

                start_row = table.cursor_row
                await pilot.press("down")
                await pilot.pause(0.1)
                self.assertEqual(table.cursor_row, min(table.row_count - 1, start_row + 1))

                await pilot.press("up")
                await pilot.pause(0.1)
                self.assertEqual(table.cursor_row, start_row)

                await pilot.press("pagedown")
                await pilot.pause(0.1)
                self.assertGreaterEqual(table.cursor_row, start_row)

                await pilot.press("home")
                await pilot.pause(0.1)
                self.assertEqual(table.cursor_row, 0)

                await pilot.press("end")
                await pilot.pause(0.1)
                self.assertEqual(table.cursor_row, table.row_count - 1)

                await pilot.press("a")
                await pilot.pause(0.2)
                self.assertTrue(search.has_focus)
                self.assertIn("a", search.value.lower())

                await pilot.press("ctrl+f")
                await pilot.pause(0.1)
                self.assertTrue(search.has_focus)

                await pilot.press("escape")
                await pilot.pause(0.1)
                self.assertTrue(table.has_focus)

                await pilot.press("f1")
                await pilot.pause(0.1)
                self.assertEqual(app.screen_stack[-1].__class__.__name__, "HelpScreen")
                await pilot.press("escape")

                await pilot.press("f10")
                await pilot.pause(0.1)
                self.assertEqual(app.screen_stack[-1].__class__.__name__, "DrivePickerScreen")
                await pilot.press("escape")

                await pilot.press("delete")
                await pilot.pause(0.1)
                self.assertEqual(app.screen_stack[-1].__class__.__name__, "ConfirmDeleteScreen")
                await pilot.press("escape")

                if size[0] >= 120:
                    self.assertTrue(preview.display)
                    await pilot.press("f11")
                    await pilot.pause(0.1)
                    self.assertFalse(preview.display)
                else:
                    self.assertFalse(preview.display)


if __name__ == "__main__":
    unittest.main()
