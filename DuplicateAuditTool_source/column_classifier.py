# Source Generated with Decompyle++
# File: column_classifier.pyc (Python 3.12)

"""
column_classifier.py
--------------------
Automatic column-type detection + audit-role inference for the
SQL-based Duplicate Audit Tool (v2).

The UI lets the user select arbitrary columns. This module inspects the
DATA (not just dtypes — Excel lies about dtypes) and classifies each
selected column into one of:

    EXCLUDED      almost entirely null            -> ignored (warned)
    DATE          datetime / parseable dates      -> day-window comparison
    CATEGORICAL   low-cardinality codes & ids     -> exact match / blocking
    ALNUM_ID      high-card mixed letters+digits  -> canonical + edit distance
    NUMERIC_ID    high-card digit identifiers     -> canonical + edit distance
    MEASURE       true numeric quantities         -> tolerance / sign / shift
    TEXT          names / free text               -> fuzzy token matching

…and then infers the audit ROLES used by the matching engine:

    invoice_number, amount, date, vendor_id, vendor_name, code

Everything is overridable: pass `overrides={'ColName': 'MEASURE', ...}`
and/or `role_overrides={'invoice_number': 'MyCol', ...}`.
"""
from dataclasses import dataclass, field
from typing import Dict, List, Optional
import pandas as pd
EXCLUDED = 'EXCLUDED'
DATE = 'DATE'
CATEGORICAL = 'CATEGORICAL'
ALNUM_ID = 'ALNUM_ID'
NUMERIC_ID = 'NUMERIC_ID'
MEASURE = 'MEASURE'
TEXT = 'TEXT'
_HINTS = {
    'amount': ('amount', 'amt', 'total', 'value', 'price', 'tax', 'net', 'gross'),
    'date': ('date', 'dt', 'day'),
    'id': ('id', 'code', 'number', 'num', 'no_', 'doc', 'ref', 'document'),
    'name': ('name', 'vendor', 'supplier', 'desc', 'party', 'payee'),
    'invoice': ('invoice', 'inv', 'bill'),
    'vendor': ('vendor', 'supplier', 'payee', 'party'),
    'year': ('year', 'yr', 'period', 'fy') }

def _has_hint(col = None, group = None):
    pass
# WARNING: Decompyle incomplete

ColumnProfile = <NODE:12>()

def profile_column(df = None, col = None, sample = dataclass):
    s = df[col]
    n = len(s)
    null_ratio = float(s.isna().mean()) if n else 1
    p = ColumnProfile(name = col, col_type = TEXT, null_ratio = null_ratio)
    if null_ratio >= 0.95:
        p.col_type = EXCLUDED
        p.notes.append(f'''{null_ratio * 100:.0f}% null — excluded from matching''')
        return p
    nonnull = None.dropna()
    if len(nonnull) > sample:
        nonnull = nonnull.sample(sample, random_state = 0)
    p.n_unique = int(s.nunique(dropna = True))
    p.uniqueness = p.n_unique / max(n, 1)
    if pd.api.types.is_datetime64_any_dtype(s):
        p.col_type = DATE
        return p
    if not None(col, 'date') and pd.api.types.is_numeric_dtype(s):
        
        try:
            parsed = pd.to_datetime(nonnull.astype(str), errors = 'coerce', format = 'mixed')
            if parsed.notna().mean() >= 0.9:
                p.col_type = DATE
                return p
            txt = nonnull.astype(str).str.strip()
            p.alpha_ratio = float(txt.str.contains('[A-Za-z]').mean())
            p.digit_ratio = float(txt.str.contains('[0-9]').mean())
            p.mixed_ratio = float(txt.str.contains('^(?=.*[A-Za-z])(?=.*[0-9])').mean())
            numeric = pd.to_numeric(txt.str.replace(',', '', regex = False), errors = 'coerce')
            numeric_ratio = float(numeric.notna().mean())
            if numeric_ratio >= 0.95:
                vals = numeric.dropna()
                p.has_decimals = bool((vals % 1 != 0).any())
                p.has_negatives = bool((vals < 0).any())
            if _has_hint(col, 'name'):
                _has_hint(col, 'name')
                if p.alpha_ratio >= 0.8:
                    p.alpha_ratio >= 0.8
            is_namey = p.mixed_ratio < 0.3
            if is_namey:
                p.col_type = TEXT
                p.notes.append('name-like column -> fuzzy text matching')
                return p
            if None.uniqueness < 0.05 and p.n_unique <= 50:
                p.col_type = CATEGORICAL
                return p
            if None >= 0.95:
                amount_hint = _has_hint(col, 'amount')
                id_hint = _has_hint(col, 'id')
                if p.has_decimals and p.has_negatives or amount_hint:
                    if not id_hint and p.has_decimals and p.has_negatives and amount_hint:
                        p.col_type = NUMERIC_ID
                    else:
                        p.col_type = MEASURE
                        if not p.has_decimals and p.has_negatives:
                            p.notes.append('classified MEASURE by name hint')
                    if p.col_type == MEASURE:
                        return p
                    p.col_type = None
                    p.notes.append('integer identifier (no decimals/negatives)')
                    return p
                if (None.mixed_ratio >= 0.3 or p.digit_ratio >= 0.5) and p.uniqueness >= 0.3:
                    p.col_type = ALNUM_ID
                    return p
                p.col_type = None
                return p
            except Exception:
                continue



def classify_columns(df = None, selected = None, overrides = None):
    '''Profile + classify each selected column. `overrides` wins.'''
    if not selected:
        selected
    selected = list(df.columns)
    if not overrides:
        overrides
    overrides = { }
    out = { }
    for col in selected:
        if col not in df.columns:
            continue
        prof = profile_column(df, col)
        if col in overrides:
            prof.notes.append(f'''user override: {prof.col_type} -> {overrides[col]}''')
            prof.col_type = overrides[col]
        out[col] = prof
    return out


def infer_roles(profiles = None, role_overrides = None):
    """
    Map classified columns onto the audit roles the engine understands.
    Returns {'invoice_number': col|None, 'amount': col|None, 'date': col|None,
             'vendor_id': col|None, 'vendor_name': col|None, 'codes': [cols],
             'extra_ids': [cols], 'extra_measures': [cols]}
    """
    if not role_overrides:
        role_overrides
    role_overrides = { }
    roles = {
        'invoice_number': None,
        'amount': None,
        'date': None,
        'vendor_id': None,
        'vendor_name': None,
        'codes': [],
        'extra_ids': [],
        'extra_measures': [] }
# WARNING: Decompyle incomplete

ROLE_DESCRIPTIONS = [
    ('invoice_number', 'Identifier (matched for duplicates)'),
    ('amount', 'Amount'),
    ('date', 'Date'),
    ('vendor_id', 'Party / entity ID'),
    ('vendor_name', 'Party / entity name')]
_EXTRA_ROLE_DESCRIPTIONS = [
    ('extra_ids', 'Other identifier columns'),
    ('extra_measures', 'Other amount columns'),
    ('codes', 'Other code columns')]

def describe(profiles = None, roles = None):
    lines = [
        'Column classification:']
    for name, p in profiles.items():
        note = f'''  ({'; '.join(p.notes)})''' if p.notes else ''
        lines.append(f'''  {name:22s} -> {p.col_type:12s} uniq={p.uniqueness * 100:5.1f}%{note}''')
    lines.append('')
    lines.append('Detected roles (which of your columns each role uses):')
    for key, label in ROLE_DESCRIPTIONS:
        col = roles.get(key)
        lines.append(f'''  {label:35s} -> {col if col else '(none detected)'}''')
    for key, label in _EXTRA_ROLE_DESCRIPTIONS:
        cols = roles.get(key)
        if not cols:
            continue
        lines.append(f'''  {label:35s} -> {cols}''')
    return '\n'.join(lines)

