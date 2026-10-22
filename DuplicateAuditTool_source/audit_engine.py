# Source Generated with Decompyle++
# File: audit_engine.pyc (Python 3.12)

'''
audit_engine.py
---------------
SQL-based Duplicate Audit Engine (v2) — fully offline, no cloud, no
embedding API.

Pipeline
========
1.  Column classification + role inference (column_classifier.py).
2.  History & current data are normalized and loaded into SQLite
    (in-memory by default) with canonical columns + indexes.
3.  CANDIDATE GENERATION via multi-pass SQL blocking (high recall):
      B1  same vendor-id        AND amount within tolerance band
      B2  same canonical invoice number (any vendor)      <- catches
          vendor-id / vendor-name manipulation
      B3  same vendor-id        AND same date
      B4  same vendor CLUSTER (fuzzy name) AND amount band <- catches
          tweaked vendor ids ("21490" for "21494")
      B5  same vendor cluster   AND same 4-char invoice prefix
          (amount-agnostic; catches tweaked-amount + tweaked-number)
4.  PAIR SCORING in Python with rapidfuzz (Damerau-Levenshtein handles
    transposed digits) + the audit TEST BATTERY:
      T1 exact_duplicate     vendor + canonical invoice + |amount| all equal
      T2 manipulation        same canonical invoice, amount/date/vendor tweaked
      T3 manipulation        invoice near-identical + |amount| equal
      T4 manipulation        invoice near-identical + amount within tolerance
      T5 manipulation        invoice near-identical + vendor identical
                             (amount changed)
5.  Best verdict per current row -> result dataframe compatible with the
    existing UI (Match_Status / Similarity_Score / Matching_History_Index)
    plus Audit_Tier and a human-readable Match_Reason.

Word-like identifiers (e.g. "PRE-FUNDING": fewer than 4 digits) only
count as near-identical when the amount ALSO matches exactly — appending
"1" to a funding label is a new document, not a tweak.
'''
import re
import time
import sqlite3
import logging
from typing import Callable, Dict, List, Optional
import numpy as np
import pandas as pd
from rapidfuzz import fuzz
from rapidfuzz.distance import DamerauLevenshtein
from normalizers import canon_id, canon_code, canon_name_tokens, amount_cents, amount_signed, is_word_like_id, _base_string
from column_classifier import classify_columns, infer_roles, describe, EXCLUDED
logger = logging.getLogger(__name__)
logging.basicConfig(level = logging.INFO, format = '%(asctime)s - %(levelname)s - %(message)s')
TIER_TO_STATUS = {
    'exact_duplicate': 'Exact_match',
    'manipulation_suspect': 'Potential_duplicate',
    'new_entry': 'New_entry' }

class SQLAuditEngine:
    AMT_TOL_REL = 0.05
    SIM_NEAR = 0.75
    SIM_HIGH = 0.875
    VENDOR_FUZZ = 0.7
    VENDOR_CLUSTER = 0.85
    WORD_ID_SIM = 0.9
    FEE_FREQ_MAX = 10
    TOP_K = 5
    _BENIGN_CHARS = ' ().,'
    
    def __init__(self = None, db_path = None, status_callback = None, progress_callback = (':memory:', None, None)):
        self.db_path = db_path
        self._status_cb = status_callback
        self._progress_cb = progress_callback
        self.history_df = None
        self.current_df = None
        self.history_path = None
        self.profiles = None
        self.roles = { }
        self.result_df = None
        self.timings = { }

    
    def _status(self = None, msg = None):
        logger.info(msg)
        if self._status_cb:
            
            try:
                self._status_cb(msg)
                return None
                return None
            except Exception:
                return None


    
    def _progress(self = None, value = None):
        if self._progress_cb:
            
            try:
                self._progress_cb(value)
                return None
                return None
            except Exception:
                return None


    
    def load(self, history_df, current_df = None, columns = None, type_overrides = None, role_overrides = (None, None, None, None), history_path = ('history_df', pd.DataFrame, 'current_df', pd.DataFrame, 'columns', Optional[List[str]], 'type_overrides', Optional[Dict[(str, str)]], 'role_overrides', Optional[Dict[(str, str)]], 'history_path', Optional[str], 'return', None)):
        self.history_df = history_df.reset_index(drop = True)
        self.current_df = current_df.reset_index(drop = True)
        self.history_path = history_path
    # WARNING: Decompyle incomplete

    
    def _norm_frame(self = None, df = None):
        r = self.roles
        out = pd.DataFrame(index = df.index)
        inv_col = r.get('invoice_number')
        out['inv_raw'] = df[inv_col].map(_base_string) if inv_col else ''
        out['inv_canon'] = df[inv_col].map(canon_id) if inv_col else ''
        benign_tbl = str.maketrans('', '', self._BENIGN_CHARS)
        out['inv_benign'] = out['inv_raw'].str.upper().str.translate(benign_tbl)
        amt_col = r.get('amount')
        out['amt_cents'] = df[amt_col].map(amount_cents) if amt_col else None
        out['amt_signed'] = df[amt_col].map(amount_signed) if amt_col else None
        vid_col = r.get('vendor_id')
        out['vid'] = df[vid_col].map(canon_code) if vid_col else ''
        vname_col = r.get('vendor_name')
        out['vname_raw'] = df[vname_col].map(_base_string) if vname_col else ''
        out['vname_canon'] = df[vname_col].map(canon_name_tokens) if vname_col else ''
        date_col = r.get('date')
        if date_col:
            dt = pd.to_datetime(df[date_col], errors = 'coerce')
            out['dt'] = (dt - pd.Timestamp('1970-01-01')).dt.days
            out['dt'] = out['dt'].astype('Int64')
        else:
            out['dt'] = pd.array([
                None] * len(df), dtype = 'Int64')
        out['inv_prefix'] = out['inv_canon'].str[:4]
        return out

    LEGAL_TOKENS = {
        'bv',
        'co',
        'lp',
        'nv',
        'sa',
        'inc',
        'llc',
        'llp',
        'ltd',
        'plc',
        'pte',
        'corp',
        'gmbh',
        'lmtd',
        'company',
        'limited',
        'corporation',
        'incorporated'}
    _vendor_name_sim = (lambda cls = None, a = None, b = classmethod: pass# WARNING: Decompyle incomplete
)()
    GENERIC_TOKENS = {
        'group',
        'power',
        'works',
        'agency',
        'energy',
        'global',
        'marine',
        'office',
        'supply',
        'freight',
        'service',
        'systems',
        'trading',
        'catering',
        'holdings',
        'security',
        'services',
        'supplies',
        'logistics',
        'marketing',
        'resources',
        'solutions',
        'consulting',
        'industries',
        'management',
        'consultants',
        'engineering',
        'enterprises',
        'communication',
        'international',
        'communications'}
    
    def _vendor_clusters(self = None, names = None):
        '''
        Union-find fuzzy clustering of unique canonical vendor names.
        Two passes link a pair:
          1. word-aware similarity >= VENDOR_CLUSTER, or
          2. DISTINCTIVE-TOKEN booster: the pair shares a rare brand word
             (>= 4 chars, non-generic, appearing in <= 2 vendor names) —
             links semantic rewrites that keep the brand word, e.g.
             "DELTA POWER ENGINEERING" ~ "DELTA ENERGY WORKS".
        '''
        pass
    # WARNING: Decompyle incomplete

    _ensure_schema = (lambda conn = None: conn.executescript('\n            CREATE TABLE IF NOT EXISTS meta (\n                k TEXT PRIMARY KEY,\n                file_path TEXT, row_count INTEGER, columns_json TEXT,\n                created TIMESTAMP DEFAULT CURRENT_TIMESTAMP);\n            CREATE TABLE IF NOT EXISTS hist (rid INTEGER PRIMARY KEY,\n                vid TEXT, vname TEXT, vcluster INTEGER,\n                inv TEXT, inv_benign TEXT, inv_prefix TEXT,\n                amt_cents INTEGER, amt_signed REAL, dt INTEGER);\n            CREATE TABLE IF NOT EXISTS cur (rid INTEGER PRIMARY KEY,\n                vid TEXT, vname TEXT, vcluster INTEGER,\n                inv TEXT, inv_benign TEXT, inv_prefix TEXT,\n                amt_cents INTEGER, amt_signed REAL, dt INTEGER);\n            CREATE TABLE IF NOT EXISTS cand (c_rid INTEGER, h_rid INTEGER,\n                block TEXT, PRIMARY KEY (c_rid, h_rid)) WITHOUT ROWID;\n            CREATE INDEX IF NOT EXISTS ix_h_vid ON hist (vid, amt_cents);\n            CREATE INDEX IF NOT EXISTS ix_h_inv ON hist (inv);\n            CREATE INDEX IF NOT EXISTS ix_h_dt  ON hist (vid, dt);\n            CREATE INDEX IF NOT EXISTS ix_h_vc  ON hist (vcluster, amt_cents);\n            CREATE INDEX IF NOT EXISTS ix_h_pre ON hist (vcluster, inv_prefix);\n        ')conn.commit())()
    
    def _history_cache_key(self = None):
        import json
        sel = sorted(self.profiles.keys()) if self.profiles else []
    # WARNING: Decompyle incomplete

    
    def _history_cache_valid(self = None, conn = None):
        '''True when the persistent `hist` table matches the loaded file.'''
        if self.history_path or self.db_path == ':memory:':
            return False
        row = conn.execute("SELECT file_path, row_count, columns_json FROM meta WHERE k='history'").fetchone()
        if not row:
            return False
        if row[0] == self.history_path:
            row[0] == self.history_path
            if row[1] == len(self.history_df):
                row[1] == len(self.history_df)
        ok = row[2] == self._history_cache_key()
        if ok:
            n = conn.execute('SELECT count(*) FROM hist').fetchone()[0]
            ok = n == len(self.history_df)
        return bool(ok)

    _iter_rows = (lambda nf = None: pass# WARNING: Decompyle incomplete
)()
    _INSERT_SQL = 'INSERT INTO {} (rid, vid, vname, vcluster, inv, inv_benign, inv_prefix, amt_cents, amt_signed, dt) VALUES (?,?,?,?,?,?,?,?,?,?)'
    
    def _store_history(self = None, conn = None, hist_n = None):
        conn.execute('DELETE FROM hist')
        conn.executemany(self._INSERT_SQL.format('hist'), self._iter_rows(hist_n))
        conn.execute("DELETE FROM meta WHERE k='history'")
        if not self.history_path:
            self.history_path
        conn.execute("INSERT INTO meta (k, file_path, row_count, columns_json) VALUES ('history', ?, ?, ?)", ('', len(self.history_df), self._history_cache_key()))
        conn.commit()

    
    def _store_current(self = None, conn = None, cur_n = None):
        conn.execute('DELETE FROM cur')
        conn.execute('DELETE FROM cand')
        conn.executemany(self._INSERT_SQL.format('cur'), self._iter_rows(cur_n))
        conn.commit()

    
    def reset_history_cache(self = None):
        '''Drop the persisted history table (e.g. after history changed).'''
        if self.db_path == ':memory:':
            return None
        conn = sqlite3.connect(self.db_path)
        self._ensure_schema(conn)
        conn.execute('DELETE FROM hist')
        conn.execute("DELETE FROM meta WHERE k='history'")
        conn.commit()
        conn.close()
        self._status('Persistent history cache cleared')

    
    def _generate_candidates(self = None, conn = None):
        tol = self.AMT_TOL_REL
        blocks = {
            'B1': f'''\n                SELECT c.rid AS c_rid, h.rid AS h_rid\n                FROM cur c JOIN hist h ON c.vid = h.vid\n                WHERE c.vid != \'\' AND c.amt_cents IS NOT NULL AND h.amt_cents IS NOT NULL\n                  AND abs(c.amt_cents - h.amt_cents)\n                      <= {tol} * max(c.amt_cents, h.amt_cents) + 1\n            ''',
            'B2': "\n                SELECT c.rid AS c_rid, h.rid AS h_rid\n                FROM cur c JOIN hist h ON c.inv = h.inv\n                WHERE c.inv != ''\n            ",
            'B3': "\n                SELECT c.rid AS c_rid, h.rid AS h_rid\n                FROM cur c JOIN hist h ON c.vid = h.vid AND c.dt = h.dt\n                WHERE c.vid != '' AND c.dt IS NOT NULL\n            ",
            'B4': f'''\n                SELECT c.rid AS c_rid, h.rid AS h_rid\n                FROM cur c JOIN hist h ON c.vcluster = h.vcluster\n                WHERE c.vcluster >= 0 AND c.amt_cents IS NOT NULL AND h.amt_cents IS NOT NULL\n                  AND abs(c.amt_cents - h.amt_cents)\n                      <= {tol} * max(c.amt_cents, h.amt_cents) + 1\n            ''',
            'B5': '\n                SELECT c.rid AS c_rid, h.rid AS h_rid\n                FROM cur c JOIN hist h\n                    ON c.vcluster = h.vcluster AND c.inv_prefix = h.inv_prefix\n                WHERE c.vcluster >= 0 AND length(c.inv) >= 5 AND length(h.inv) >= 5\n            ',
            'B6': f'''\n                SELECT c.rid AS c_rid, h.rid AS h_rid\n                FROM cur c JOIN hist h ON c.amt_cents = h.amt_cents\n                WHERE c.amt_cents IS NOT NULL AND c.amt_cents > 0\n                  AND length(c.inv) >= 7 AND length(h.inv) >= 7\n                  AND c.amt_cents IN (SELECT amt_cents FROM hist\n                                      GROUP BY amt_cents\n                                      HAVING count(*) <= {self.FEE_FREQ_MAX})\n            ''' }
        cur = conn.cursor()
        total = 0
        for tag, sql in blocks.items():
            t0 = time.time()
            cur.execute(f'''INSERT OR IGNORE INTO cand (c_rid, h_rid, block) SELECT q.c_rid, q.h_rid, \'{tag}\' FROM ({sql}) q''')
            n = cur.rowcount
            total += max(n, 0)
            self._status(f'''  block {tag}: +{n} pairs ({time.time() - t0:.2f}s)''')
        conn.commit()
        n_all = cur.execute('SELECT count(*) FROM cand').fetchone()[0]
        self._status(f'''Candidate pairs after dedup: {n_all}''')
        return n_all

    _sequential_siblings = (lambda a = None, b = None, max_step = staticmethod: if a == b:
Falsei = 0n = min(len(a), len(b))if i < n and a[i] == b[i]:
i += 1if i < n and a[i] == b[i]:
continuetb = b[i:]ta = a[i:]if not ta or tb:
Falseif not ta.isdigit() or tb.isdigit():
Falseif abs(len(ta) - len(tb)) > 1:
Falseif sorted(ta) == sorted(tb):
Falsetry:
abs(int(ta) - int(tb)) <= max_stepexcept ValueError:
False)()
    _period_rollover = (lambda cur = None, hist = None: if cur and hist and cur == hist or len(cur) != len(hist):
Falsep = 0if p < len(cur) and cur[p] == hist[p]:
p += 1if p < len(cur) and cur[p] == hist[p]:
continues = 0if s < len(cur) - p and cur[-1 - s] == hist[-1 - s]:
s += 1if s < len(cur) - p and cur[-1 - s] == hist[-1 - s]:
continuehist_mid = hist[p:len(hist) - s]cur_mid = cur[p:len(cur) - s]if not cur_mid and hist_mid and cur_mid.isdigit() or hist_mid.isdigit():
Falseif not  <= 1, len(cur_mid) or 1, len(cur_mid) <= 4:
FalseFalseif not s < 2 or (lambda .0: pass# WARNING: Decompyle incomplete
)(suffix()):
            return False
        if  < 0, int(cur_mid) - int(hist_mid):
             < 0, int(cur_mid) - int(hist_mid)
            return 0, int(cur_mid) - int(hist_mid) <= 5
         < 0, int(cur_mid) - int(hist_mid)
        return 0, int(cur_mid) - int(hist_mid)
)()
    
    def _classify_pair(self = None, c = None, h = None):
        '''c/h: dict-like rows. Returns verdict dict or None (not a duplicate).'''
        inv_h = h['inv']
        inv_c = c['inv']
        if bool(inv_c):
            bool(inv_c)
        inv_eq = inv_c == inv_h
        if inv_eq:
            inv_sim = 1
        elif inv_c and inv_h:
            inv_sim = DamerauLevenshtein.normalized_similarity(inv_c, inv_h)
            if len(inv_c) >= 5 and len(inv_h) >= 5:
                if inv_c in inv_h or inv_h in inv_c:
                    inv_sim = max(inv_sim, 0.9)
                else:
                    inv_sim = 0
        if bool(c['vid']):
            bool(c['vid'])
        vid_eq = c['vid'] == h['vid']
        if bool(c['vname']):
            bool(c['vname'])
        vname_eq = c['vname'] == h['vname']
        if vname_eq:
            vendor_sim = 1
        elif c['vname'] and h['vname']:
            vendor_sim = self._vendor_name_sim(c['vname'], h['vname'])
        elif vid_eq:
            pass
        
        vendor_sim = 0
        if not vid_eq:
            vid_eq
            if not vname_eq:
                vname_eq
        vendor_ok = vendor_sim >= self.VENDOR_FUZZ
        if c['amt_cents'] is not None:
            c['amt_cents'] is not None
        amt_eq = c['amt_cents'] == h['amt_cents']
    # WARNING: Decompyle incomplete

    
    def _build_reason_labels(self = None):
        '''
        Derive the words used in Match_Reason from the ACTUAL columns the
        user selected (via the inferred roles), so explanations name the
        real columns — e.g. "Reference_No" / "Debtor_Name" / "Amount" —
        instead of hardcoded "invoice number" / "vendor" / "amount". This
        makes the tool\'s reasoning correct for ANY dataset (collections,
        AP, anything), never tied to invoice terminology.
        '''
        if not self.roles:
            self.roles
        r = { }
        inv_col = r.get('invoice_number')
        vname_col = r.get('vendor_name')
        vid_col = r.get('vendor_id')
        amt_col = r.get('amount')
        date_col = r.get('date')
        self._lbl_id = str(inv_col) if inv_col else 'identifier'
        if vname_col:
            pass
        elif vid_col:
            pass
        
        self._lbl_party = 'party'
        self._lbl_party_id = str(vid_col) if vid_col else self._lbl_party
        self._lbl_amount = str(amt_col) if amt_col else 'amount'
        self._lbl_date = str(date_col) if date_col else 'date'
        self._status(f'''Explanation labels -> identifier=\'{self._lbl_id}\', party=\'{self._lbl_party}\', amount=\'{self._lbl_amount}\', date=\'{self._lbl_date}\'''')

    L_ID = (lambda self = None: getattr(self, '_lbl_id', 'identifier'))()
    L_PARTY = (lambda self = None: getattr(self, '_lbl_party', 'party'))()
    L_PARTY_ID = (lambda self = None: getattr(self, '_lbl_party_id', 'party id'))()
    L_AMT = (lambda self = None: getattr(self, '_lbl_amount', 'amount'))()
    L_DATE = (lambda self = None: getattr(self, '_lbl_date', 'date'))()
    
    def run(self = None):
        pass
    # WARNING: Decompyle incomplete


