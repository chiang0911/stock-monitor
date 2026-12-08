import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from validate_update import preserve_history


class UpdateValidationTests(unittest.TestCase):
    def test_rejects_a_reduced_history_snapshot(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for name, rows in (("old", [1, 2]), ("new", [1])):
                snapshot = root/name/"history"/"20261207"/"index.json"
                snapshot.parent.mkdir(parents=True)
                snapshot.write_text(json.dumps({"rows": rows}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "歷史資料筆數減少"):
                preserve_history(root/"old", root/"new")
            self.assertEqual(json.loads((root/"old/history/20261207/index.json").read_text()), {"rows": [1, 2]})

    def test_no_private_update_when_staged_validation_fails(self):
        from validate_update import main

        with TemporaryDirectory() as directory:
            root = Path(directory)
            before = root/"v3.json"
            before.write_text('{"date":"20261207"}', encoding="utf-8")
            with (
                patch("sys.argv", ["validate_update.py", "--private-data-dir", str(root)]),
                patch.dict("os.environ", {"GITHUB_ACTIONS": ""}),
                patch("subprocess.run"),
                patch("validate_update.validate_snapshot", side_effect=ValueError("來源失敗")),
                self.assertRaisesRegex(ValueError, "來源失敗"),
            ):
                main()
            self.assertEqual(before.read_text(), '{"date":"20261207"}')
