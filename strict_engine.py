"""
strict_engine.py
----------------
SQLAuditEngine with a stricter verdict filter for purchase-ledger data, where a Reference is NOT
a unique key and suppliers bill consecutive invoice numbers and fixed recurring amounts.

Nothing in DuplicateAuditTool_source is changed: this subclass only DROPS verdicts the engine
produced. Every row that is kept carries the engine's own Match_Status and Match_Reason.

    T1  exact duplicate                  kept as is
    T2  same Reference, other part tweaked
                                         kept only when the amount is also the same (within 1%)
                                         - a reused Reference with a different amount (card
                                           statements, vehicle registrations, "BANK CHARGES") is dropped
    T3  near-identical Reference, same amount
                                         kept only for a typo / added prefix or suffix, with the same
                                         date, and not a consecutive document of one series
    T4 - T7                              dropped (near-identical reference with a changed amount,
                                         or a different reference altogether)
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'DuplicateAuditTool_source'))

from rapidfuzz.distance import DamerauLevenshtein
from audit_engine import SQLAuditEngine


class StrictSQLAuditEngine(SQLAuditEngine):
    T2_AMT_TOL = 0.01

    def _classify_pair(self, c, h):
        v = super()._classify_pair(c, h)
        if v is None or v['tier'] != 'manipulation_suspect':
            return v                                     # exact duplicates and recurring markers untouched
        test = v['test']
        if test == 'T2':
            a, b = c['amt_cents'], h['amt_cents']
            same_amount = a is not None and b is not None and abs(a - b) <= self.T2_AMT_TOL * max(a, b, 1) + 1
            return v if same_amount else None
        if test == 'T3':
            inv_c, inv_h = c['inv'], h['inv']
            dist = DamerauLevenshtein.distance(inv_c, inv_h)
            typo_like = dist <= 1 or (dist == 2 and (inv_c in inv_h or inv_h in inv_c))
            same_date = c['dt'] is not None and c['dt'] == h['dt']
            consecutive = self._sequential_siblings(inv_c, inv_h)
            return v if typo_like and same_date and not consecutive else None
        return None
