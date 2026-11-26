"""A new audit run must replace stale status workbooks with empty results."""

import sys
import unittest
from pathlib import Path
from uuid import uuid4

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "DuplicateAuditTool_source"))
from dat_v2_process import DuplicateAuditProcessor


class ResultExportTests(unittest.TestCase):
    def test_empty_exact_results_replace_stale_workbook(self):
        workspace = Path(__file__).resolve().parents[1]
        directory = Path(__file__).resolve().parent / f"_result_export_{uuid4().hex}"
        directory.mkdir()
        assert directory.resolve().is_relative_to(workspace)
        try:
            exact_path = directory / "audit_results_Exact_match.xlsx"
            pd.DataFrame([{"Match_Status": "Exact_match"}]).to_excel(exact_path, index=False)

            processor = DuplicateAuditProcessor(db_path=":memory:")
            processor.result_df = pd.DataFrame([
                {"Vendor code": 598, "Match_Status": "Potential_duplicate"}
            ])
            processor.save_results(str(directory))

            exact = pd.read_excel(exact_path)
            self.assertTrue(exact.empty)
            self.assertIn("Match_Status", exact.columns)
        finally:
            for name in ("all", "Exact_match", "Potential_duplicate", "New_entry"):
                (directory / f"audit_results_{name}.xlsx").unlink(missing_ok=True)
            directory.rmdir()


if __name__ == "__main__":
    unittest.main()
