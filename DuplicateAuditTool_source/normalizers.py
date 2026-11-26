'''
normalizers.py
--------------
Canonicalization helpers for the SQL-based Duplicate Audit Tool (v2).

These functions defeat the common invoice-manipulation tricks:
  - punctuation / symbol injection      : "I2@02$40400105#" -> "i20240400105"
  - case changes                        : "SIMBA l0gistics"
  - homoglyph substitution (IDs only)   : o->0, i->1, l->1  ("Ooo000035400" -> "000000035400")
  - leading-zero padding                : "000000035888" -> "35888"
  - Excel float artifacts               : 1500000936.0 -> "1500000936"

NOTE: vendor NAMES are canonicalized *without* the homoglyph map and
*without* zero-stripping, so that "SIMBA L0gIStICS" is detected as a
*tweaked* (not equal) name — which is what audit labelers expect.
'''
import re
import math
from typing import Optional
_HOMOGLYPH = str.maketrans({
    'o': '0',
    'i': '1',
    'l': '1' })
_FLOAT_TAIL = re.compile('\\.0+$')
_NON_ALNUM = re.compile('[^a-z0-9]+')

def _base_string(val=None) -> str:
    '''Robust string conversion (handles NaN / None / floats from Excel).'''
    if val is None:
        return ''
    if isinstance(val, float):
        if math.isnan(val):
            return ''
        if val == int(val):
            return str(int(val))
    s = str(val).strip()
    if s.lower() in ('nan', 'none', 'nat'):
        return ''
    return s


def canon_id(val=None) -> str:
    '''
    Canonical form of an IDENTIFIER (invoice number, document number...).
    lowercase -> strip non-alphanumerics -> homoglyph map -> strip leading zeros.
    '''
    s = _base_string(val).lower()
    if not s:
        return ''
    s = _FLOAT_TAIL.sub('', s)
    s = _NON_ALNUM.sub('', s)
    s = s.translate(_HOMOGLYPH)
    stripped = s.lstrip('0')
    if stripped:
        return stripped
    return s


def canon_code(val=None) -> str:
    '''Canonical form of a CATEGORICAL code (vendor id, currency...).'''
    s = _base_string(val).lower()
    if not s:
        return ''
    s = _FLOAT_TAIL.sub('', s)
    return _NON_ALNUM.sub('', s)


def canon_name(val=None) -> str:
    '''
    Canonical form of a NAME (vendor name).
    lowercase + alphanumerics only. NO homoglyph map (a homoglyph in a
    vendor name is itself a manipulation signal we want to detect).
    '''
    s = _base_string(val).lower()
    if not s:
        return ''
    return _NON_ALNUM.sub('', s)


def canon_name_tokens(val=None) -> str:
    '''
    Word-preserving canonical form of a NAME: lowercase, punctuation
    replaced by single spaces. Keeps token boundaries so the matcher can
    recognise abbreviations ("ENG" vs "ENGINEERING") and ignore legal
    suffixes ("CORP LMTD" vs "PTE LTD").
    '''
    s = _base_string(val).lower()
    if not s:
        return ''
    s = _NON_ALNUM.sub(' ', s)
    return ' '.join(s.split())


def amount_cents(val=None) -> Optional[int]:
    '''Absolute amount in integer cents (None when not parseable).'''
    s = _base_string(val).replace(',', '')
    if not s:
        return None
    try:
        return int(round(abs(float(s)) * 100))
    except (ValueError, TypeError):
        return None


def amount_signed(val=None) -> Optional[float]:
    s = _base_string(val).replace(',', '')
    if not s:
        return None
    try:
        return float(s)
    except (ValueError, TypeError):
        return None


def digit_count(canon: str) -> int:
    return sum(ch.isdigit() for ch in canon)


def is_word_like_id(canon: str) -> bool:
    """
    True when an identifier is mostly a WORD (e.g. 'PRE-FUNDING').
    For word-like ids, near-similarity is meaningless ('PRE-FUNDING1'
    is a different document) unless the amount also matches exactly.
    """
    return digit_count(canon) < 4
