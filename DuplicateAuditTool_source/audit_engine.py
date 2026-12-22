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
import threading
from concurrent.futures import CancelledError
from contextlib import closing
from typing import Callable, Dict, List, Optional
import numpy as np
import pandas as pd
from rapidfuzz import fuzz
from rapidfuzz.distance import DamerauLevenshtein
from normalizers import canon_id, canon_code, canon_name_tokens, amount_cents, amount_signed, is_word_like_id, _base_string
from column_classifier import classify_columns, infer_roles, describe, EXCLUDED
logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
TIER_TO_STATUS = {
    'exact_duplicate': 'Exact_match',
    'manipulation_suspect': 'Potential_duplicate',
    'new_entry': 'New_entry'}


class SQLAuditEngine:
    AMT_TOL_REL = 0.05
    SIM_NEAR = 0.75
    SIM_HIGH = 0.875
    VENDOR_FUZZ = 0.7
    VENDOR_CLUSTER = 0.85
    WORD_ID_SIM = 0.9
    FEE_FREQ_MAX = 10
    TOP_K = 5
    VID_OVERLAP_MIN = 0.05
    _BENIGN_CHARS = ' ().,'

    # Strict mode: keep only the verdicts that are reliable on ledgers where a reference is not a
    # unique key (suppliers bill consecutive invoice numbers and fixed recurring amounts):
    #   T2  kept only when the amount is also the same (within STRICT_T2_AMT_TOL)
    #   T3  kept only for a typo / added prefix or suffix, on the same date (when a date column
    #       exists), and not a consecutive document of one series
    #   T4-T7 dropped
    STRICT_T2_AMT_TOL = 0.01

    def __init__(self, db_path: str = ':memory:',
                 status_callback: Optional[Callable[[str], None]] = None,
                 progress_callback: Optional[Callable[[float], None]] = None,
                 strict: bool = False,
                 cancel_event: Optional[threading.Event] = None):
        self._cancel_event = cancel_event if cancel_event is not None else threading.Event()
        self.strict = strict
        self.db_path = db_path
        self._status_cb = status_callback
        self._progress_cb = progress_callback
        self.history_df = None
        self.current_df = None
        self.history_path = None
        self.profiles = None
        self.roles = {}
        self.result_df = None
        self.timings = {}

    def _check_cancelled(self) -> None:
        if self._cancel_event.is_set():
            raise CancelledError('Audit cancelled')

    def _status(self, msg: str) -> None:
        self._check_cancelled()
        logger.info(msg)
        if self._status_cb:
            try:
                self._status_cb(msg)
            except Exception:
                pass
        self._check_cancelled()

    def _progress(self, value: float) -> None:
        self._check_cancelled()
        if self._progress_cb:
            try:
                self._progress_cb(value)
            except Exception:
                pass
        self._check_cancelled()

    def load(self, history_df: pd.DataFrame, current_df: pd.DataFrame,
             columns: Optional[List[str]] = None,
             type_overrides: Optional[Dict[str, str]] = None,
             role_overrides: Optional[Dict[str, str]] = None,
             history_path: Optional[str] = None) -> None:
        self._check_cancelled()
        self.history_df = history_df.reset_index(drop=True)
        self.current_df = current_df.reset_index(drop=True)
        self.history_path = history_path
        cols = columns or [c for c in history_df.columns if c in current_df.columns]
        self.profiles = classify_columns(self.history_df, cols, overrides=type_overrides)
        self.roles = infer_roles(self.profiles, role_overrides)
        dropped = [p.name for p in self.profiles.values() if p.col_type == EXCLUDED]
        if dropped:
            self._status(f'Excluded near-empty columns: {dropped}')
        self._status('\n' + describe(self.profiles, self.roles))

    def _norm_frame(self, df: pd.DataFrame) -> pd.DataFrame:
        self._check_cancelled()
        r = self.roles
        out = pd.DataFrame(index=df.index)
        inv_col = r.get('invoice_number')
        out['inv_raw'] = df[inv_col].map(_base_string) if inv_col else ''
        out['inv_canon'] = df[inv_col].map(canon_id) if inv_col else ''
        benign_tbl = str.maketrans('', '', self._BENIGN_CHARS)
        out['inv_benign'] = out['inv_raw'].str.upper().str.translate(benign_tbl)
        self._check_cancelled()
        amt_col = r.get('amount')
        out['amt_cents'] = df[amt_col].map(amount_cents) if amt_col else None
        out['amt_signed'] = df[amt_col].map(amount_signed) if amt_col else None
        vid_col = r.get('vendor_id')
        out['vid'] = df[vid_col].map(canon_code) if vid_col else ''
        vname_col = r.get('vendor_name')
        out['vname_raw'] = df[vname_col].map(_base_string) if vname_col else ''
        out['vname_canon'] = df[vname_col].map(canon_name_tokens) if vname_col else ''
        self._check_cancelled()
        scope_cols = r.get('scope') or []
        if scope_cols:
            out['scope'] = df[scope_cols].astype(object).apply(lambda col: col.map(canon_code)).apply('|'.join, axis=1)
        else:
            out['scope'] = ''
        date_col = r.get('date')
        if date_col:
            dt = self._parse_dates(df[date_col])
            out['dt'] = (dt - pd.Timestamp('1970-01-01')).dt.days
            out['dt'] = out['dt'].astype('Int64')
        else:
            out['dt'] = pd.array([None] * len(df), dtype='Int64')
        out['inv_prefix'] = out['inv_canon'].str[:4]
        self._check_cancelled()
        return out

    @staticmethod
    def _parse_dates(s: pd.Series) -> pd.Series:
        '''Dates as datetimes. Text dates are read day-first when the data proves it
        (a day above 12 in the first position and none in the second), else month-first.'''
        if pd.api.types.is_datetime64_any_dtype(s):
            return s
        parts = s.dropna().astype(str).head(5000).str.extract(r'^\s*(\d{1,2})[/.\-](\d{1,2})[/.\-]\d{2,4}\b')
        parts = parts.dropna().apply(pd.to_numeric)
        dayfirst = bool(len(parts)) and bool((parts[0] > 12).any()) and not bool((parts[1] > 12).any())
        return pd.to_datetime(s, errors='coerce', dayfirst=dayfirst)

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
        'incorporated',
        'srl',
        'spa',
        'sas',
        'sarl',
        'sasu',
        'snc',
        'sl',
        'ag',
        'kg',
        'sro'}

    @classmethod
    def _strip_legal(cls, name: str) -> str:
        '''Drop legal-form tokens, incl. a dotted suffix like "s r l" / "s p a".'''
        toks = [t for t in name.split() if t not in cls.LEGAL_TOKENS]
        i = len(toks)
        while i > 0 and len(toks[i - 1]) == 1:
            i -= 1
        if i > 0 and len(toks) - i >= 2:
            toks = toks[:i]
        return ' '.join(toks)

    @classmethod
    def _vendor_name_sim(cls, a: str, b: str) -> float:
        '''
        Word-aware vendor-name similarity on token-canonical names.
        Handles:
          - abbreviations:  "delta power eng" ~ "delta power engineering"
            (token-prefix match)
          - legal-suffix changes: "delta power corp lmtd" ~
            "delta power engineering" (suffix tokens ignored)
          - typos/homoglyphs inside words (per-token fuzzy >= 80)
        '''
        if not a or not b:
            return 0
        if a == b:
            return 1
        # Compare on the names WITHOUT their legal form, otherwise two unrelated
        # companies sharing "SRL" / "S.P.A." look (near-)identical.
        sa, sb = cls._strip_legal(a), cls._strip_legal(b)
        if sa and sb:
            base = max(fuzz.ratio(sa, sb), fuzz.token_set_ratio(sa, sb)) / 100
        else:
            base = max(fuzz.ratio(a, b), fuzz.token_set_ratio(a, b)) / 100
        ta = (sa or a).split()
        tb = (sb or b).split()
        if ta and tb:
            if len(ta) > len(tb):
                ta, tb = tb, ta
            matched = sum(
                1 for t1 in ta
                if any(
                    t1 == t2
                    or (len(t1) >= 3 and len(t2) >= 3 and (t2.startswith(t1) or t1.startswith(t2)))
                    or fuzz.ratio(t1, t2) >= 80
                    for t2 in tb))
            base = max(base, matched / len(ta))
        return base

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

    def _vendor_clusters(self, names: List[str]) -> Dict[str, int]:
        '''
        Union-find fuzzy clustering of unique canonical vendor names.
        Two passes link a pair:
          1. word-aware similarity >= VENDOR_CLUSTER, or
          2. DISTINCTIVE-TOKEN booster: the pair shares a rare brand word
             (>= 4 chars, non-generic, appearing in <= 2 vendor names) —
             links semantic rewrites that keep the brand word, e.g.
             "DELTA POWER ENGINEERING" ~ "DELTA ENERGY WORKS".
        '''
        from collections import Counter
        uniq = sorted({n for n in names if n})
        parent = {n: n for n in uniq}

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a, b):
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra

        name_tokens = {
            n: {
                t for t in n.split()
                if len(t) >= 4
                and not t.isdigit()
                and t not in self.LEGAL_TOKENS
                and t not in self.GENERIC_TOKENS}
            for n in uniq}
        token_df = Counter(t for toks in name_tokens.values() for t in toks)
        for i, a in enumerate(uniq):
            self._check_cancelled()
            for b in uniq[i + 1:]:
                self._check_cancelled()
                if self._vendor_name_sim(a, b) >= self.VENDOR_CLUSTER:
                    union(a, b)
                    continue
                if not any(token_df[t] <= 2 for t in name_tokens[a] & name_tokens[b]):
                    continue
                union(a, b)
        ids = {}
        for n in uniq:
            root = find(n)
            ids.setdefault(root, len(ids))
        return {n: ids[find(n)] for n in uniq}

    @staticmethod
    def _ensure_schema(conn: sqlite3.Connection) -> None:
        conn.executescript('''
            CREATE TABLE IF NOT EXISTS meta (
                k TEXT PRIMARY KEY,
                file_path TEXT, row_count INTEGER, columns_json TEXT,
                created TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE IF NOT EXISTS hist (rid INTEGER PRIMARY KEY,
                vid TEXT, vname TEXT, vcluster INTEGER,
                inv TEXT, inv_benign TEXT, inv_prefix TEXT,
                amt_cents INTEGER, amt_signed REAL, dt INTEGER, scope TEXT DEFAULT '');
            CREATE TABLE IF NOT EXISTS cur (rid INTEGER PRIMARY KEY,
                vid TEXT, vname TEXT, vcluster INTEGER,
                inv TEXT, inv_benign TEXT, inv_prefix TEXT,
                amt_cents INTEGER, amt_signed REAL, dt INTEGER, scope TEXT DEFAULT '');
            CREATE TABLE IF NOT EXISTS cand (c_rid INTEGER, h_rid INTEGER,
                block TEXT, PRIMARY KEY (c_rid, h_rid)) WITHOUT ROWID;
            CREATE INDEX IF NOT EXISTS ix_h_vid ON hist (vid, amt_cents);
            CREATE INDEX IF NOT EXISTS ix_h_inv ON hist (inv);
            CREATE INDEX IF NOT EXISTS ix_h_dt  ON hist (vid, dt);
            CREATE INDEX IF NOT EXISTS ix_h_vc  ON hist (vcluster, amt_cents);
            CREATE INDEX IF NOT EXISTS ix_h_pre ON hist (vcluster, inv_prefix);
        ''')
        for table in ('hist', 'cur'):       # history cache files created before `scope` existed
            if 'scope' not in [r[1] for r in conn.execute(f'PRAGMA table_info({table})')]:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN scope TEXT DEFAULT ''")
        conn.commit()

    def _history_cache_key(self) -> str:
        import json
        sel = sorted(self.profiles.keys()) if self.profiles else []
        return json.dumps({
            'columns': sel,
            'roles': {k: v for k, v in self.roles.items() if isinstance(v, str)},
            'scope': sorted(self.roles.get('scope') or [])})

    def _history_cache_valid(self, conn: sqlite3.Connection) -> bool:
        '''True when the persistent `hist` table matches the loaded file.'''
        if not self.history_path or self.db_path == ':memory:':
            return False
        row = conn.execute("SELECT file_path, row_count, columns_json FROM meta WHERE k='history'").fetchone()
        if not row:
            return False
        ok = (row[0] == self.history_path
              and row[1] == len(self.history_df)
              and row[2] == self._history_cache_key())
        if ok:
            n = conn.execute('SELECT count(*) FROM hist').fetchone()[0]
            ok = n == len(self.history_df)
        return bool(ok)

    def _iter_rows(self, nf: pd.DataFrame):
        for rid, row in nf.iterrows():
            self._check_cancelled()
            yield (
                int(rid),
                row['vid'],
                row['vname_canon'],
                int(row['vcluster']),
                row['inv_canon'],
                row['inv_benign'],
                row['inv_prefix'],
                None if pd.isna(row['amt_cents']) else int(row['amt_cents']),
                None if pd.isna(row['amt_signed']) else float(row['amt_signed']),
                None if pd.isna(row['dt']) else int(row['dt']),
                row['scope'])

    _INSERT_SQL = 'INSERT INTO {} (rid, vid, vname, vcluster, inv, inv_benign, inv_prefix, amt_cents, amt_signed, dt, scope) VALUES (?,?,?,?,?,?,?,?,?,?,?)'

    def _store_history(self, conn: sqlite3.Connection, hist_n: pd.DataFrame) -> None:
        conn.execute('DELETE FROM hist')
        conn.executemany(self._INSERT_SQL.format('hist'), self._iter_rows(hist_n))
        conn.execute("DELETE FROM meta WHERE k='history'")
        conn.execute(
            "INSERT INTO meta (k, file_path, row_count, columns_json) VALUES ('history', ?, ?, ?)",
            (self.history_path or '', len(self.history_df), self._history_cache_key()))
        conn.commit()

    def _store_current(self, conn: sqlite3.Connection, cur_n: pd.DataFrame) -> None:
        conn.execute('DELETE FROM cur')
        conn.execute('DELETE FROM cand')
        conn.executemany(self._INSERT_SQL.format('cur'), self._iter_rows(cur_n))
        conn.commit()

    def reset_history_cache(self) -> None:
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

    def _generate_candidates(self, conn: sqlite3.Connection) -> int:
        tol = self.AMT_TOL_REL
        blocks = {
            'B1': f'''
                SELECT c.rid AS c_rid, h.rid AS h_rid
                FROM cur c JOIN hist h ON c.vid = h.vid AND c.scope = h.scope
                WHERE c.vid != '' AND c.amt_cents IS NOT NULL AND h.amt_cents IS NOT NULL
                  AND abs(c.amt_cents - h.amt_cents)
                      <= {tol} * max(c.amt_cents, h.amt_cents) + 1
            ''',
            'B2': """
                SELECT c.rid AS c_rid, h.rid AS h_rid
                FROM cur c JOIN hist h ON c.inv = h.inv AND c.scope = h.scope
                WHERE c.inv != ''
            """,
            'B3': """
                SELECT c.rid AS c_rid, h.rid AS h_rid
                FROM cur c JOIN hist h ON c.vid = h.vid AND c.dt = h.dt AND c.scope = h.scope
                WHERE c.vid != '' AND c.dt IS NOT NULL
            """,
            'B4': f'''
                SELECT c.rid AS c_rid, h.rid AS h_rid
                FROM cur c JOIN hist h ON c.vcluster = h.vcluster AND c.scope = h.scope
                WHERE c.vcluster >= 0 AND c.amt_cents IS NOT NULL AND h.amt_cents IS NOT NULL
                  AND abs(c.amt_cents - h.amt_cents)
                      <= {tol} * max(c.amt_cents, h.amt_cents) + 1
            ''',
            'B5': '''
                SELECT c.rid AS c_rid, h.rid AS h_rid
                FROM cur c JOIN hist h
                    ON c.vcluster = h.vcluster AND c.inv_prefix = h.inv_prefix AND c.scope = h.scope
                WHERE c.vcluster >= 0 AND length(c.inv) >= 5 AND length(h.inv) >= 5
            ''',
            'B6': f'''
                SELECT c.rid AS c_rid, h.rid AS h_rid
                FROM cur c JOIN hist h ON c.amt_cents = h.amt_cents AND c.scope = h.scope
                WHERE c.amt_cents IS NOT NULL AND c.amt_cents > 0
                  AND length(c.inv) >= 7 AND length(h.inv) >= 7
                  AND c.amt_cents IN (SELECT amt_cents FROM hist
                                      GROUP BY amt_cents
                                      HAVING count(*) <= {self.FEE_FREQ_MAX})
            '''}
        cur = conn.cursor()
        total = 0
        for tag, sql in blocks.items():
            self._check_cancelled()
            t0 = time.time()
            cur.execute(f"INSERT OR IGNORE INTO cand (c_rid, h_rid, block) SELECT q.c_rid, q.h_rid, '{tag}' FROM ({sql}) q")
            n = cur.rowcount
            total += max(n, 0)
            self._status(f'  block {tag}: +{n} pairs ({time.time() - t0:.2f}s)')
        conn.commit()
        n_all = cur.execute('SELECT count(*) FROM cand').fetchone()[0]
        self._status(f'Candidate pairs after dedup: {n_all}')
        return n_all

    @staticmethod
    def _sequential_siblings(a: str, b: str, max_step: int = 100) -> bool:
        '''
        True when two canonical ids look like LEGITIMATE consecutive
        documents of the same series: identical prefix + small numeric
        increment in the trailing digit block (e.g. BOM-2024-0209 vs
        BOM-2024-0210). Digit TRANSPOSITIONS (41523 vs 41532) keep the
        same digit multiset and are NOT siblings — that's a fraud trick.
        '''
        if a == b:
            return False
        i = 0
        n = min(len(a), len(b))
        while i < n and a[i] == b[i]:
            i += 1
        ta, tb = a[i:], b[i:]
        if not ta or not tb:
            return False
        if not ta.isdigit() or not tb.isdigit():
            return False
        if abs(len(ta) - len(tb)) > 1:
            return False
        if sorted(ta) == sorted(tb):
            return False
        try:
            return abs(int(ta) - int(tb)) <= max_step
        except ValueError:
            return False

    @staticmethod
    def _period_rollover(cur: str, hist: str) -> bool:
        '''
        True when `cur` is `hist` with only an embedded PERIOD/YEAR token
        bumped FORWARD while the trailing sequence number is preserved —
        i.e. the next-billing-period reference of the same series:

            sun25 3601  ->  sun26 3601      (year 25 -> 26)
            zen2025 3601 -> zen2026 3601    (year 2025 -> 2026)

        This is the hallmark of legitimate billing rolling into a new
        period, NOT a re-bill of the same document. It is deliberately
        distinct from a digit transposition (which has no preserved digit
        suffix) and from a sequential sibling (handled separately).

        NOTE: a SINGLE such pair is still ambiguous with year-digit fraud,
        so the caller only treats it as legitimate when it appears as a
        COHORT (see the rollover-cohort demotion in run()).
        '''
        if not cur or not hist or cur == hist or len(cur) != len(hist):
            return False
        p = 0
        while p < len(cur) and cur[p] == hist[p]:
            p += 1
        s = 0
        while s < len(cur) - p and cur[-1 - s] == hist[-1 - s]:
            s += 1
        cur_mid, hist_mid = cur[p:len(cur) - s], hist[p:len(hist) - s]
        if not (cur_mid and hist_mid and cur_mid.isdigit() and hist_mid.isdigit()):
            return False
        if not 1 <= len(cur_mid) <= 4:
            return False
        suffix = cur[len(cur) - s:]
        if s < 2 or not any(ch.isdigit() for ch in suffix):
            return False
        return 0 < int(cur_mid) - int(hist_mid) <= 5

    def _classify_pair(self, c, h) -> Optional[Dict]:
        '''c/h: dict-like rows. Returns verdict dict or None (not a duplicate).

        When no amount column is available (it is missing from one of the
        files) the amount is simply not compared: it neither confirms nor
        rules out a duplicate, and the reason text says so.
        '''
        verdict = self._classify_pair_inner(c, h)
        if verdict is not None and self.strict:
            verdict = self._strict_filter(verdict, c, h)
        if verdict is None or getattr(self, '_has_amount', True):
            return verdict
        reason = verdict.get('reason', '')
        for phrase in (f', identical {self.L_AMT}', f' + identical {self.L_AMT}',
                       f'; {self.L_AMT} changed', f', {self.L_AMT} changed'):
            reason = reason.replace(phrase, '')
        if reason:
            verdict['reason'] = reason + ' (amount not compared: column missing)'
        return verdict

    def _strict_filter(self, verdict: Dict, c, h) -> Optional[Dict]:
        '''Strict mode: drop the weak "manipulation" verdicts (see STRICT_T2_AMT_TOL above).
        Exact duplicates and the recurring-series markers pass through untouched.'''
        if verdict['tier'] != 'manipulation_suspect':
            return verdict
        test = verdict['test']
        if test == 'T2':
            if not getattr(self, '_has_amount', True):
                return verdict
            a, b = c['amt_cents'], h['amt_cents']
            if a is None or b is None:
                return None
            return verdict if abs(a - b) <= self.STRICT_T2_AMT_TOL * max(a, b, 1) + 1 else None
        if test == 'T3':
            inv_c, inv_h = c['inv'], h['inv']
            dist = DamerauLevenshtein.distance(inv_c, inv_h)
            typo_like = dist <= 1 or (dist == 2 and (inv_c in inv_h or inv_h in inv_c))
            same_date = (not self.roles.get('date')) or (c['dt'] is not None and c['dt'] == h['dt'])
            consecutive = self._sequential_siblings(inv_c, inv_h)
            return verdict if typo_like and same_date and not consecutive else None
        return None

    def _classify_pair_inner(self, c, h) -> Optional[Dict]:
        inv_c, inv_h = c['inv'], h['inv']
        inv_eq = bool(inv_c) and inv_c == inv_h
        if inv_eq:
            inv_sim = 1
        elif inv_c and inv_h:
            inv_sim = DamerauLevenshtein.normalized_similarity(inv_c, inv_h)
            if (len(inv_c) >= 5 and len(inv_h) >= 5
                    and (inv_c in inv_h or inv_h in inv_c)):
                inv_sim = max(inv_sim, 0.9)
        else:
            inv_sim = 0
        vid_eq = bool(c['vid']) and c['vid'] == h['vid']
        vname_eq = bool(c['vname']) and c['vname'] == h['vname']
        if vname_eq:
            vendor_sim = 1
        elif c['vname'] and h['vname']:
            vendor_sim = self._vendor_name_sim(c['vname'], h['vname'])
        else:
            vendor_sim = 1 if vid_eq else 0
        vendor_ok = vid_eq or vname_eq or vendor_sim >= self.VENDOR_FUZZ
        # Vendor identity: every available part (code, name) must agree. A
        # selected vendor ID must also be present on both sides for an exact match.
        parts = []
        if getattr(self, '_has_vendor_id', True) and c['vid'] and h['vid']:
            parts.append(vid_eq)
        if c['vname'] and h['vname']:
            parts.append(vname_eq)
        vendor_known = bool(parts)
        names_compared = bool(c['vname'] and h['vname'])
        vendor_identical = all(parts) and (not self._has_vendor_id or vid_eq)
        if not vendor_known:
            vendor_ok = True    # no vendor info on either side: vendor is skipped
        amt_eq = c['amt_cents'] is not None and c['amt_cents'] == h['amt_cents']
        if c['amt_cents'] is not None and h['amt_cents'] is not None:
            denom = max(c['amt_cents'], h['amt_cents'], 1)
            amt_close = abs(c['amt_cents'] - h['amt_cents']) <= self.AMT_TOL_REL * denom + 1
        else:
            amt_close = False
        if not getattr(self, '_has_amount', True):
            amt_eq = amt_close = True
        sign_flip = (amt_eq
                     and c['amt_signed'] is not None
                     and h['amt_signed'] is not None
                     and c['amt_signed'] == -h['amt_signed']
                     and c['amt_signed'] != 0)
        date_eq = c['dt'] is not None and c['dt'] == h['dt']
        word_like = is_word_like_id(inv_c)
        benign_eq = bool(c['inv_benign']) and c['inv_benign'] == h['inv_benign']
        rev_like = inv_c.endswith('rev') or inv_h.endswith('rev')
        if inv_eq and amt_eq and sign_flip and rev_like:
            return None
        date_ok = c['dt'] is None or h['dt'] is None or c['dt'] == h['dt']

        # T1: exact duplicate
        if inv_eq and benign_eq and amt_eq and vendor_identical and date_ok:
            reason = (f'T1: same {self.L_PARTY if names_compared else self.L_PARTY_ID}, identical {self.L_ID}, identical {self.L_AMT}'
                      if vendor_known else
                      f'T1: identical {self.L_ID}, identical {self.L_AMT} ({self.L_PARTY} not compared: missing)')
            if sign_flip:
                reason += ' (sign-flipped pair)'
            return dict(tier='exact_duplicate', score=1, reason=reason,
                        inv_sim=1, test='T1', date_eq=date_eq)

        # T2: same canonical invoice, something else tweaked
        has_amount = getattr(self, '_has_amount', True)
        if inv_eq and ((vendor_known and vendor_ok) or (amt_eq and has_amount)):
            tweaks = []
            if not benign_eq:
                tweaks.append(f'symbols injected into {self.L_ID}')
            if not amt_eq:
                tweaks.append(f'{self.L_AMT} changed')
            if self._has_vendor_id and not vid_eq:
                tweaks.append(f'{self.L_PARTY_ID} changed' if c['vid'] and h['vid']
                              else f'{self.L_PARTY_ID} missing')
            if c['vname'] and h['vname'] and not vname_eq and vendor_sim < 1:
                tweaks.append(f'{self.L_PARTY} tweaked (sim={vendor_sim:.2f})')
            if not date_eq:
                tweaks.append(f'{self.L_DATE} changed (re-submission)')
            reason = (f'T2: identical {self.L_ID} (canonical); '
                      + (', '.join(tweaks) if tweaks else 'metadata tweaked'))
            return dict(tier='manipulation_suspect', score=0.98, reason=reason,
                        inv_sim=1, test='T2', date_eq=date_eq)

        if not inv_c or not inv_h:
            return None
        if not vendor_known:
            # No vendor info to corroborate a fuzzy match: only identical references count.
            return None
        if not has_amount:
            # Without an amount, near-identical references (e.g. consecutive
            # invoices of one vendor) cannot be told apart from re-bills, so
            # only identical (canonical) references are judged.
            return None
        if inv_c + 'rev' == inv_h or inv_h + 'rev' == inv_c:
            return None
        if inv_c.endswith('rev') and inv_h.endswith('rev'):
            return None

        # T3w: word-like identifiers need an identical amount
        if word_like:
            if inv_sim >= self.WORD_ID_SIM and amt_eq and vendor_ok and has_amount:
                return dict(
                    tier='manipulation_suspect',
                    score=0.9 * inv_sim,
                    reason=(f'T3w: word-like {self.L_ID} near-identical '
                            f'(sim={inv_sim:.2f}) + identical {self.L_AMT}'),
                    inv_sim=inv_sim, test='T3w', date_eq=date_eq)
            return None

        sibling = self._sequential_siblings(inv_c, inv_h, max_step=100)
        sibling_loose = sibling or self._sequential_siblings(inv_c, inv_h, max_step=1000)
        if getattr(self, '_has_vendor_id', True):
            vendor_full = vid_eq and vname_eq
        else:
            vendor_full = vname_eq

        # T3: near-identical invoice + identical amount
        if inv_sim >= self.SIM_NEAR and amt_eq and vendor_ok:
            if not sibling or date_eq:
                extra = ' on the SAME DAY (recurring-series re-bill)' if sibling and date_eq else ''
                return dict(
                    tier='manipulation_suspect',
                    score=0.95 * inv_sim,
                    reason=(f'T3: {self.L_ID} near-identical (sim={inv_sim:.2f}) '
                            f'+ identical {self.L_AMT}{extra}'),
                    inv_sim=inv_sim, test='T3', date_eq=date_eq,
                    vendor_full=vendor_full)
            return dict(tier='__recurring__', score=0, reason='',
                        inv_sim=inv_sim, test='amt_sibling', date_eq=date_eq)

        # T4: near-identical invoice + amount within tolerance
        if inv_sim >= self.SIM_HIGH and amt_close and vendor_ok:
            if not sibling or date_eq:
                return dict(
                    tier='manipulation_suspect',
                    score=0.9 * inv_sim,
                    reason=(f'T4: {self.L_ID} near-identical (sim={inv_sim:.2f}) '
                            f'+ {self.L_AMT} within {self.AMT_TOL_REL * 100:.0f}%'),
                    inv_sim=inv_sim, test='T4', date_eq=date_eq,
                    vendor_full=vendor_full)
            return dict(tier='__recurring__', score=0, reason='',
                        inv_sim=inv_sim, test='amt_sibling', date_eq=date_eq)

        # T5: near-identical invoice + near-identical vendor (amount changed)
        if (inv_sim >= self.SIM_HIGH and vendor_sim >= 0.95
                and not sibling_loose
                and not (inv_c.endswith('rev') and inv_h.endswith('rev'))):
            is_rollover = self._period_rollover(inv_c, inv_h)
            if is_rollover and not amt_close:
                return None
            alpha_prefix = ''.join(ch for ch in inv_c[:6] if not ch.isdigit())
            series_sig = (c['vname'], alpha_prefix, len(inv_c))
            return dict(
                tier='manipulation_suspect',
                score=0.85 * inv_sim,
                reason=(f'T5: {self.L_ID} near-identical (sim={inv_sim:.2f}), '
                        f'same {self.L_PARTY}, {self.L_AMT} changed'),
                inv_sim=inv_sim, test='T5', date_eq=date_eq,
                vendor_full=vendor_full, series_sig=series_sig,
                is_rollover=is_rollover)

        if sibling_loose and vendor_ok and inv_sim >= 0.7:
            return dict(tier='__recurring__', score=0, reason='',
                        inv_sim=inv_sim, test='seq_sibling', date_eq=date_eq)

        # T6: same vendor + same date + same (rare) amount, different invoice
        if (amt_eq and date_eq and vendor_ok and not rev_like
                and c['amt_cents']
                and self._amt_freq.get(c['amt_cents'], 0) <= self.FEE_FREQ_MAX):
            return dict(
                tier='manipulation_suspect',
                score=0.8,
                reason=(f'T6: same {self.L_PARTY}, same {self.L_DATE}, '
                        f'identical {self.L_AMT}, different {self.L_ID}'),
                inv_sim=inv_sim, test='T6', date_eq=date_eq)

        # T7: name-agnostic (vendor unrelated) catches on long ids + rare amounts
        if (not vendor_ok and not word_like and not rev_like
                and len(inv_c) >= 7 and len(inv_h) >= 7 and c['amt_cents']):
            rare = self._amt_freq.get(c['amt_cents'], 0) <= self.FEE_FREQ_MAX
            if inv_sim >= self.SIM_NEAR and amt_eq and rare:
                return dict(
                    tier='manipulation_suspect',
                    score=0.9 * inv_sim,
                    reason=(f'T7: same rare {self.L_AMT} + near-identical {self.L_ID} '
                            f'(sim={inv_sim:.2f}), unrelated {self.L_PARTY} (name-agnostic)'),
                    inv_sim=inv_sim, test='T7', date_eq=date_eq,
                    vendor_full=False)
            if inv_eq and amt_close and not amt_eq:
                return dict(
                    tier='manipulation_suspect',
                    score=0.88,
                    reason=(f'T7: identical distinctive {self.L_ID} + {self.L_AMT} '
                            f'within tolerance, unrelated {self.L_PARTY} (name-agnostic)'),
                    inv_sim=inv_sim, test='T7', date_eq=date_eq,
                    vendor_full=False)
        return None

    def _build_reason_labels(self) -> None:
        '''
        Derive the words used in Match_Reason from the ACTUAL columns the
        user selected (via the inferred roles), so explanations name the
        real columns — e.g. "Reference_No" / "Debtor_Name" / "Amount" —
        instead of hardcoded "invoice number" / "vendor" / "amount". This
        makes the tool's reasoning correct for ANY dataset (collections,
        AP, anything), never tied to invoice terminology.
        '''
        r = self.roles or {}
        inv_col = r.get('invoice_number')
        vname_col = r.get('vendor_name')
        vid_col = r.get('vendor_id')
        amt_col = r.get('amount')
        date_col = r.get('date')
        self._lbl_id = str(inv_col) if inv_col else 'identifier'
        if vname_col:
            self._lbl_party = str(vname_col)
        elif vid_col:
            self._lbl_party = str(vid_col)
        else:
            self._lbl_party = 'party'
        self._lbl_party_id = str(vid_col) if vid_col else self._lbl_party
        self._lbl_amount = str(amt_col) if amt_col else 'amount'
        self._lbl_date = str(date_col) if date_col else 'date'
        self._status(f"Explanation labels -> identifier='{self._lbl_id}', party='{self._lbl_party}', amount='{self._lbl_amount}', date='{self._lbl_date}'")

    @property
    def L_ID(self) -> str:
        return getattr(self, '_lbl_id', 'identifier')

    @property
    def L_PARTY(self) -> str:
        return getattr(self, '_lbl_party', 'party')

    @property
    def L_PARTY_ID(self) -> str:
        return getattr(self, '_lbl_party_id', 'party id')

    @property
    def L_AMT(self) -> str:
        return getattr(self, '_lbl_amount', 'amount')

    @property
    def L_DATE(self) -> str:
        return getattr(self, '_lbl_date', 'date')

    def run(self) -> pd.DataFrame:
        self._check_cancelled()
        if self.history_df is None or self.current_df is None:
            raise ValueError('Call load() first')
        # Always release SQLite resources, including on cancellation or errors.
        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.set_progress_handler(lambda: int(self._cancel_event.is_set()), 1000)
            try:
                return self._run(conn)
            except sqlite3.OperationalError:
                self._check_cancelled()
                raise

    def _run(self, conn: sqlite3.Connection) -> pd.DataFrame:
        t_all = time.time()
        self._progress(5)
        self._has_vendor_id = bool(self.roles.get('vendor_id'))
        self._has_amount = bool(self.roles.get('amount'))
        if not self._has_amount:
            self._status('No amount column in both files — amount is skipped; duplicates are judged on the remaining columns.')
        if not self._has_vendor_id:
            self._status('No vendor/party-ID column detected — vendor identity will be judged on the name column alone.')
        self._build_reason_labels()
        self._ensure_schema(conn)
        reuse_history = self._history_cache_valid(conn)

        # ---- normalize ----
        t0 = time.time()
        cur_n = self._norm_frame(self.current_df)
        if reuse_history:
            self._status(f'Reusing persisted history table from SQL cache ({self.db_path})')
            hist_names = [r[0] for r in conn.execute('SELECT DISTINCT vname FROM hist')]
            hist_n = None
        else:
            hist_n = self._norm_frame(self.history_df)
            hist_names = hist_n['vname_canon'].tolist()
        clusters = self._vendor_clusters(list(hist_names) + cur_n['vname_canon'].tolist())
        cur_n['vcluster'] = cur_n['vname_canon'].map(clusters).fillna(-1).astype(int)
        if hist_n is not None:
            hist_n['vcluster'] = hist_n['vname_canon'].map(clusters).fillna(-1).astype(int)
        self.timings['normalize'] = time.time() - t0
        self._status(
            f'Normalized {len(cur_n)} current rows'
            + ('' if reuse_history else f' + {len(hist_n)} history rows')
            + f" ({self.timings['normalize']:.2f}s); {len(set(clusters.values()))} vendor clusters")
        self._progress(25)

        # ---- load into SQLite ----
        t0 = time.time()
        if reuse_history:
            conn.executemany(
                'UPDATE hist SET vcluster=? WHERE vname=?',
                [(cid, name) for name, cid in clusters.items()])
            conn.commit()
        else:
            self._store_history(conn, hist_n)
        self._store_current(conn, cur_n)
        cur_vids = {r[0] for r in conn.execute("SELECT DISTINCT vid FROM cur WHERE vid != ''")}
        hist_vids = {r[0] for r in conn.execute("SELECT DISTINCT vid FROM hist WHERE vid != ''")}
        if self._has_vendor_id and cur_vids and hist_vids:
            overlap = len(cur_vids & hist_vids) / len(cur_vids)
            if overlap < self.VID_OVERLAP_MIN:
                self._status(f'Only {overlap * 100:.1f}% of current vendor codes appear in history; '
                             'exact matches still require equal vendor codes. '
                             'Cross-code candidates may be potential duplicates.')
        self._amt_freq = dict(conn.execute(
            'SELECT amt_cents, count(*) FROM hist WHERE amt_cents IS NOT NULL GROUP BY amt_cents'))
        self.timings['sql_load'] = time.time() - t0
        self._progress(45)

        # ---- candidate generation ----
        t0 = time.time()
        self._status('Generating candidate pairs (SQL multi-pass blocking)...')
        self._generate_candidates(conn)
        self.timings['blocking'] = time.time() - t0
        self._progress(65)

        # ---- pair scoring ----
        t0 = time.time()
        q = '''
            SELECT cand.c_rid, cand.h_rid, cand.block,
                   c.vid, c.vname, c.inv, c.inv_benign, c.amt_cents, c.amt_signed, c.dt,
                   h.vid, h.vname, h.inv, h.inv_benign, h.amt_cents, h.amt_signed, h.dt
            FROM cand
            JOIN cur c  ON c.rid = cand.c_rid
            JOIN hist h ON h.rid = cand.h_rid
        '''
        FIELDS = ('vid', 'vname', 'inv', 'inv_benign', 'amt_cents', 'amt_signed', 'dt')
        TIER_RANK = {'exact_duplicate': 2, 'manipulation_suspect': 1}
        best = {}
        topk = {}
        recur_amt = {}
        recur_seq = {}
        n_pairs = 0
        for row in conn.execute(q):
            self._check_cancelled()
            n_pairs += 1
            c = dict(zip(FIELDS, row[3:10]))
            h = dict(zip(FIELDS, row[10:17]))
            verdict = self._classify_pair(c, h)
            c_rid, h_rid = row[0], row[1]
            if verdict is None:
                continue
            if verdict['tier'] == '__recurring__':
                pool = recur_amt if verdict['test'] == 'amt_sibling' else recur_seq
                pool[c_rid] = max(pool.get(c_rid, 0), verdict['inv_sim'])
                continue
            verdict['h_rid'] = h_rid
            cur_best = best.get(c_rid)
            key = (TIER_RANK[verdict['tier']], verdict['score'], bool(verdict.get('date_eq')))
            if cur_best is None or key > (
                    TIER_RANK[cur_best['tier']], cur_best['score'], bool(cur_best.get('date_eq'))):
                best[c_rid] = verdict
            topk.setdefault(c_rid, []).append((h_rid, verdict['score']))

        # ---- recurring-series demotion ----
        demoted = 0
        for c_rid in list(best.keys()):
            self._check_cancelled()
            v = best[c_rid]
            if not v.get('vendor_full', True) or v.get('date_eq'):
                continue
            t = v.get('test')
            if t in ('T3', 'T4') and recur_amt.get(c_rid, 0) >= v.get('inv_sim', 0):
                del best[c_rid]
                topk.pop(c_rid, None)
                demoted += 1
                continue
            if t not in ('T4', 'T5'):
                continue
            if recur_seq.get(c_rid, 0) >= v.get('inv_sim', 0) - 0.2:
                del best[c_rid]
                topk.pop(c_rid, None)
                demoted += 1
        if demoted:
            self._status(f'Recurring-series demotion: {demoted} row(s) reclassified as legitimate sequential/recurring billing')

        # ---- billing-period rollover cohort demotion ----
        ROLLOVER_COHORT_MIN = 3
        from collections import Counter
        roll_counts = Counter(
            v['series_sig'] for v in best.values()
            if v.get('test') == 'T5' and v.get('is_rollover') and v.get('series_sig'))
        cohort_sigs = {s for s, n in roll_counts.items() if n >= ROLLOVER_COHORT_MIN}
        roll_demoted = 0
        if cohort_sigs:
            for c_rid in list(best.keys()):
                self._check_cancelled()
                v = best[c_rid]
                if v.get('test') != 'T5':
                    continue
                if v.get('series_sig') not in cohort_sigs:
                    continue
                del best[c_rid]
                topk.pop(c_rid, None)
                roll_demoted += 1
            self._status(f'Billing-period rollover demotion: {roll_demoted} row(s) in {len(cohort_sigs)} series reclassified as legitimate next-period billing')
        self.timings['scoring'] = time.time() - t0
        self._status(f"Scored {n_pairs} candidate pairs ({self.timings['scoring']:.2f}s)")
        self._progress(85)

        # ---- assemble result ----
        t0 = time.time()
        records = []
        for i in range(len(self.current_df)):
            self._check_cancelled()
            row = self.current_df.iloc[i].to_dict()
            v = best.get(i)
            if v is None:
                row.update(
                    Match_Status='New_entry',
                    Similarity_Score=0,
                    Matching_History_Index=[],
                    Top_K_Indices=[],
                    Top_K_Scores=[],
                    Match_Reason='no duplicate signature found')
            else:
                pairs = sorted(topk.get(i, []), key=lambda x: -x[1])[:self.TOP_K]
                if v['tier'] == 'manipulation_suspect':
                    sim = min(0.99, max(0.8, float(v['score'])))
                    pairs = [(p[0], min(0.99, max(0.8, float(p[1])))) for p in pairs]
                else:
                    sim = float(v['score'])
                row.update(
                    Match_Status=TIER_TO_STATUS[v['tier']],
                    Similarity_Score=round(sim, 4),
                    Matching_History_Index=[int(v['h_rid'])],
                    Top_K_Indices=[int(p[0]) for p in pairs],
                    Top_K_Scores=[round(float(p[1]), 4) for p in pairs],
                    Match_Reason=v['reason'])
            records.append(row)
        self.result_df = pd.DataFrame(records)
        self.timings['assemble'] = time.time() - t0
        self.timings['total'] = time.time() - t_all
        self._status(
            f"Audit complete in {self.timings['total']:.2f}s "
            f"(blocking {self.timings['blocking']:.2f}s, scoring {self.timings['scoring']:.2f}s)")
        self._progress(100)
        return self.result_df
