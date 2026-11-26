"""Selected vendor IDs must be respected even when the ledgers use different codes."""

import sys
import unittest
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "DuplicateAuditTool_source"))
from audit_engine import SQLAuditEngine


class VendorIdMatchingTests(unittest.TestCase):
    def audit(self, current_code, history_code, current_name="SATA S.P.A."):
        common = {
            "Vendor name": "SATA S.P.A.",
            "Reference": "25111477",
            "Document Date": pd.Timestamp("2025-10-31"),
            "Amount in doc. curr.": 57.6,
        }
        current = pd.DataFrame([{"Vendor code": current_code, **common,
                                 "Vendor name": current_name}])
        history = pd.DataFrame([{"Vendor code": history_code, **common}])
        engine = SQLAuditEngine()
        engine.load(history, current, columns=list(current.columns))
        result = engine.run().iloc[0]
        return engine, result

    def test_different_selected_vendor_ids_are_not_exact(self):
        engine, result = self.audit(598, 68127)
        self.assertTrue(engine._has_vendor_id)
        self.assertEqual(result["Match_Status"], "Potential_duplicate")
        self.assertIn("Vendor code changed", result["Match_Reason"])

    def test_matching_selected_vendor_ids_can_be_exact(self):
        _, result = self.audit(598, 598)
        self.assertEqual(result["Match_Status"], "Exact_match")

    def test_missing_selected_vendor_id_is_not_exact(self):
        _, result = self.audit(None, 68127)
        self.assertNotEqual(result["Match_Status"], "Exact_match")

    def test_different_vendor_ids_with_missing_current_name_are_not_exact(self):
        _, result = self.audit(121932, 68229, current_name=None)
        self.assertEqual(result["Match_Status"], "Potential_duplicate")
        self.assertIn("Vendor code changed", result["Match_Reason"])


if __name__ == "__main__":
    unittest.main()
