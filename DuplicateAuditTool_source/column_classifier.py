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
    'date': ('date', 'dt', 'day', 'due'),
    'id': ('id', 'code', 'number', 'num', 'no_', 'doc', 'ref', 'document'),
    'name': ('name', 'vendor', 'supplier', 'desc', 'party', 'payee'),
    'invoice': ('invoice', 'inv', 'bill'),
    'vendor': ('vendor', 'supplier', 'payee', 'party'),
    'year': ('year', 'yr', 'period', 'fy') }

def _has_hint(col: str, group: str) -> bool:
    c = col.lower()
    return any(k in c for k in _HINTS[group])


# A plain "Code" / "Account" column next to a "Name" column is the supplier code.
_PARTY_ID_NAMES = ('code', 'account', 'acct', 'account code', 'account no', 'account number')
# Categorical columns that split the data into separate ledgers: a record is only ever
# compared with records that have the SAME value here (e.g. Division, Company, Branch).
_SCOPE_HINTS = ('division', 'entity', 'company', 'branch', 'plant', 'site', 'region', 'business unit')


@dataclass
class ColumnProfile:
    name: str
    col_type: str
    null_ratio: float = 0.0
    uniqueness: float = 0.0
    n_unique: int = 0
    alpha_ratio: float = 0.0
    digit_ratio: float = 0.0
    mixed_ratio: float = 0.0
    has_decimals: bool = False
    has_negatives: bool = False
    notes: List[str] = field(default_factory=list)


def profile_column(df: pd.DataFrame, col: str, sample: int = 2000) -> ColumnProfile:
    s = df[col]
    n = len(s)
    null_ratio = float(s.isna().mean()) if n else 1.0
    p = ColumnProfile(name=col, col_type=TEXT, null_ratio=null_ratio)
    if null_ratio >= 0.95:
        p.col_type = EXCLUDED
        p.notes.append(f'{null_ratio * 100:.0f}% null — excluded from matching')
        return p
    nonnull = s.dropna()
    if len(nonnull) > sample:
        nonnull = nonnull.sample(sample, random_state=0)
    p.n_unique = int(s.nunique(dropna=True))
    p.uniqueness = p.n_unique / max(n, 1)
    if pd.api.types.is_datetime64_any_dtype(s):
        p.col_type = DATE
        return p
    if _has_hint(col, 'date') and not pd.api.types.is_numeric_dtype(s):
        try:
            parsed = pd.to_datetime(nonnull.astype(str), errors='coerce', format='mixed')
            if parsed.notna().mean() >= 0.9:
                p.col_type = DATE
                return p
        except Exception:
            pass
    txt = nonnull.astype(str).str.strip()
    p.alpha_ratio = float(txt.str.contains('[A-Za-z]').mean())
    p.digit_ratio = float(txt.str.contains('[0-9]').mean())
    p.mixed_ratio = float(txt.str.contains('^(?=.*[A-Za-z])(?=.*[0-9])').mean())
    numeric = pd.to_numeric(txt.str.replace(',', '', regex=False), errors='coerce')
    numeric_ratio = float(numeric.notna().mean())
    if numeric_ratio >= 0.95:
        vals = numeric.dropna()
        p.has_decimals = bool((vals % 1 != 0).any())
        p.has_negatives = bool((vals < 0).any())
    is_namey = _has_hint(col, 'name') and p.alpha_ratio >= 0.8 and p.mixed_ratio < 0.3
    if is_namey:
        p.col_type = TEXT
        p.notes.append('name-like column -> fuzzy text matching')
        return p
    if p.uniqueness < 0.05 and p.n_unique <= 50:
        p.col_type = CATEGORICAL
        return p
    if numeric_ratio >= 0.95:
        amount_hint = _has_hint(col, 'amount')
        id_hint = _has_hint(col, 'id')
        if p.has_decimals or p.has_negatives or amount_hint:
            if id_hint and not p.has_decimals and not p.has_negatives and not amount_hint:
                p.col_type = NUMERIC_ID
            else:
                p.col_type = MEASURE
                if not p.has_decimals and not p.has_negatives:
                    p.notes.append('classified MEASURE by name hint')
            if p.col_type == MEASURE:
                return p
        p.col_type = NUMERIC_ID
        p.notes.append('integer identifier (no decimals/negatives)')
        return p
    if (p.mixed_ratio >= 0.3 or p.digit_ratio >= 0.5) and p.uniqueness >= 0.3:
        p.col_type = ALNUM_ID
        return p
    p.col_type = TEXT
    return p


def classify_columns(df: pd.DataFrame, selected: Optional[List[str]] = None, overrides: Optional[Dict[str, str]] = None) -> Dict[str, ColumnProfile]:
    '''Profile + classify each selected column. `overrides` wins.'''
    selected = selected or list(df.columns)
    overrides = overrides or {}
    out = {}
    for col in selected:
        if col not in df.columns:
            continue
        prof = profile_column(df, col)
        if col in overrides:
            prof.notes.append(f'user override: {prof.col_type} -> {overrides[col]}')
            prof.col_type = overrides[col]
        out[col] = prof
    return out


def infer_roles(profiles: Dict[str, ColumnProfile], role_overrides: Optional[Dict[str, str]] = None) -> Dict[str, Optional[str]]:
    """
    Map classified columns onto the audit roles the engine understands.
    Returns {'invoice_number': col|None, 'amount': col|None, 'date': col|None,
             'vendor_id': col|None, 'vendor_name': col|None, 'codes': [cols],
             'extra_ids': [cols], 'extra_measures': [cols]}
    """
    role_overrides = role_overrides or {}
    roles = {
        'invoice_number': None,
        'amount': None,
        'date': None,
        'vendor_id': None,
        'vendor_name': None,
        'codes': [],
        'scope': [],
        'extra_ids': [],
        'extra_measures': [] }
    ids = [p for p in profiles.values() if p.col_type in (ALNUM_ID, NUMERIC_ID)]
    measures = [p for p in profiles.values() if p.col_type == MEASURE]
    dates = [p for p in profiles.values() if p.col_type == DATE]
    cats = [p for p in profiles.values() if p.col_type == CATEGORICAL]
    texts = [p for p in profiles.values() if p.col_type == TEXT]
    # A high-cardinality vendor/party ID (e.g. 'Vendor code') is classified as an
    # identifier column; claim it as vendor_id so it never competes for invoice_number.
    for p in ids:
        if _has_hint(p.name, 'vendor') and _has_hint(p.name, 'id'):
            roles['vendor_id'] = p.name
            ids = [q for q in ids if q.name != p.name]
            break
    if ids:
        # Prefer an explicit invoice/reference column over a system document number.
        ids_sorted = sorted(ids, key=lambda p: (_has_hint(p.name, 'invoice') or 'ref' in p.name.lower(), p.uniqueness), reverse=True)
        roles['invoice_number'] = ids_sorted[0].name
        roles['extra_ids'] = [p.name for p in ids_sorted[1:]]
    if measures:
        m_sorted = sorted(measures, key=lambda p: (_has_hint(p.name, 'amount'), p.uniqueness), reverse=True)
        roles['amount'] = m_sorted[0].name
        roles['extra_measures'] = [p.name for p in m_sorted[1:]]
    if dates:
        d_sorted = sorted(dates, key=lambda p: _has_hint(p.name, 'invoice'), reverse=True)
        roles['date'] = d_sorted[0].name
    for p in cats:
        if roles['vendor_id'] is not None:
            continue
        if not _has_hint(p.name, 'vendor'):
            continue
        if not _has_hint(p.name, 'id'):
            continue
        roles['vendor_id'] = p.name
    if roles['vendor_id'] is None:
        for p in cats:
            if not _has_hint(p.name, 'vendor'):
                continue
            roles['vendor_id'] = p.name
            break
    if roles['vendor_id'] is None:
        for p in profiles.values():
            if p.col_type in (EXCLUDED, DATE, MEASURE):
                continue
            if p.name.strip().lower() in _PARTY_ID_NAMES:
                roles['vendor_id'] = p.name
                break
    # The party-ID column must not also be picked as the party NAME.
    texts = [p for p in texts if p.name != roles['vendor_id']]
    for p in texts:
        if roles['vendor_name'] is not None:
            continue
        if not _has_hint(p.name, 'vendor'):
            continue
        roles['vendor_name'] = p.name
    if roles['vendor_name'] is None:
        named = [p for p in texts if 'name' in p.name.lower()]
        if named:
            roles['vendor_name'] = named[0].name
    if roles['vendor_name'] is None and texts:
        roles['vendor_name'] = texts[0].name
    roles['scope'] = [p.name for p in cats
                      if p.name != roles['vendor_id'] and any(k in p.name.lower() for k in _SCOPE_HINTS)]
    roles['codes'] = [p.name for p in cats if p.name != roles['vendor_id'] and p.name not in roles['scope']]
    for role, col in role_overrides.items():
        roles[role] = col
    return roles


ROLE_DESCRIPTIONS = [
    ('invoice_number', 'Identifier (matched for duplicates)'),
    ('amount', 'Amount'),
    ('date', 'Date'),
    ('vendor_id', 'Party / entity ID'),
    ('vendor_name', 'Party / entity name')]
_EXTRA_ROLE_DESCRIPTIONS = [
    ('scope', 'Matched only within the same value'),
    ('extra_ids', 'Other identifier columns'),
    ('extra_measures', 'Other amount columns'),
    ('codes', 'Other code columns')]

def describe(profiles: Dict[str, ColumnProfile], roles: Dict[str, object]) -> str:
    lines = [
        'Column classification:']
    for name, p in profiles.items():
        note = f'  ({"; ".join(p.notes)})' if p.notes else ''
        lines.append(f'  {name:22s} -> {p.col_type:12s} uniq={p.uniqueness * 100:5.1f}%{note}')
    lines.append('')
    lines.append('Detected roles (which of your columns each role uses):')
    for key, label in ROLE_DESCRIPTIONS:
        col = roles.get(key)
        lines.append(f'  {label:35s} -> {col if col else "(none detected)"}')
    for key, label in _EXTRA_ROLE_DESCRIPTIONS:
        cols = roles.get(key)
        if not cols:
            continue
        lines.append(f'  {label:35s} -> {cols}')
    return '\n'.join(lines)
