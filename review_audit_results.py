"""
review_audit_results.py
-----------------------
Independent check of the Duplicate Audit Tool results (audit_results_final/).

Every Exact_match / Potential_duplicate row is re-examined against the full ledger
records (Transaction Number, invoice date, VAT, outstanding, credits ...), which the
tool itself never sees, and given a verdict:

    1 Confirmed duplicate     same reference + amount + invoice date
    2 Probable duplicate      same reference + amount (invoice date differs) or amount within 1%
    3 Possible duplicate      same supplier; reference differs by a typo or an added prefix/suffix,
                              same amount + invoice date
    4 Likely not a duplicate  same reference but a different amount (reference reused)
    5 Probably legitimate     consecutive references / credit-note style reference / batch of identical charges
    6 Likely false positive   similar reference only; different invoice date and/or amount

Also reports whether a confirmed/probable duplicate is already offset by a credit note,
and searches the New_entry rows for duplicates the tool missed.

Usage:  python review_audit_results.py
Writes: DAT-pinewood/audit_results_final/review_assessment.xlsx
"""
import os
import re
import pandas as pd
from rapidfuzz.distance import DamerauLevenshtein

HERE = os.path.dirname(os.path.abspath(__file__))
B = os.path.join(HERE, 'DAT-pinewood')
RESULTS = os.path.join(B, 'audit_results_final')

canon = lambda s: re.sub(r'[^a-z0-9]', '', str(s).lower()).lstrip('0')
to_cents = lambda s: int(round(abs(float(str(s).replace(',', ''))) * 100))


def seq(a, b, step=100):
    """Consecutive documents of one series: same prefix, small numeric step."""
    if a == b:
        return False
    i = 0
    while i < min(len(a), len(b)) and a[i] == b[i]:
        i += 1
    ta, tb = a[i:], b[i:]
    if not ta or not tb or not ta.isdigit() or not tb.isdigit() or abs(len(ta) - len(tb)) > 1 or sorted(ta) == sorted(tb):
        return False
    return abs(int(ta) - int(tb)) <= step


def ref_relation(x, y):
    if x == y:
        return 'identical'
    if seq(x, y):
        return 'sequential'
    if len(x) >= 5 and len(y) >= 5 and (x in y or y in x):
        return 'prefix/suffix'
    if len(x) == len(y):
        d = [i for i in range(len(x)) if x[i] != y[i]]
        if len(d) == 1:
            return 'one digit differs'
        if len(d) == 2 and d[1] == d[0] + 1 and x[d[0]] == y[d[1]] and x[d[1]] == y[d[0]]:
            return 'transposed digits'
    return 'other similar'


def load_full_records():
    """Full ledger rows in the same order as current_data.csv / historical_data.csv."""
    d = os.path.join(B, 'deduplicated')
    full = pd.concat([pd.read_csv(os.path.join(d, f), dtype=str, keep_default_na=False, encoding='utf-8-sig')
                      for f in sorted(os.listdir(d)) if f.endswith('.csv')], ignore_index=True)
    per = pd.to_numeric(full['Period Year']) * 100 + pd.to_numeric(full['Period Month'])
    cur, hist = full[per == per.max()].reset_index(drop=True), full[per < per.max()].reset_index(drop=True)
    for name, df in (('current_data.csv', cur), ('historical_data.csv', hist)):
        sel = pd.read_csv(os.path.join(B, 'merged', name), dtype=str, keep_default_na=False, encoding='utf-8-sig')
        assert df[sel.columns].equals(sel), f'row order mismatch with {name}'
    for df in (cur, hist):
        df['rc'] = df['Reference'].map(canon)
        df['cents'] = df['External Value'].map(to_cents)
    return cur, hist


def load_credits():
    """Count Invoice vs Credit/Reversal rows per (Division, reference, amount) over ALL categories."""
    raw = pd.concat([pd.read_csv(os.path.join(B, f), dtype=str, keep_default_na=False, encoding='utf-8-sig',
                                 usecols=['Division', 'Transaction Number', 'Transaction Category', 'Reference', 'Value'])
                     for f in sorted(os.listdir(B)) if f.endswith('.csv')], ignore_index=True)
    raw = raw.drop_duplicates(['Division', 'Transaction Number', 'Transaction Category'])
    raw['rc'] = raw['Reference'].map(canon)
    raw['cents'] = raw['Value'].map(to_cents)
    key = ['Division', 'rc', 'cents']
    inv = raw[raw['Transaction Category'] == 'Invoice'].groupby(key).size().rename('n_inv')
    crd = raw[raw['Transaction Category'].isin(['Credit', 'Reversal'])].groupby(key).size().rename('n_cred')
    return inv, crd


def classify_flagged(a, cur, hist, inv, crd):
    """Verdict + evidence for every Exact_match / Potential_duplicate row of the tool's output `a`."""
    # size of "same supplier + invoice date + amount" batches (identical recurring charges)
    gkey = ['Division', 'Code', 'cents', 'Transaction Date']
    cur['batch'] = cur.groupby(gkey)['rc'].transform('nunique')
    hist['batch'] = hist.groupby(gkey)['rc'].transform('nunique')

    rows = []
    for _, r in a[a['Match_Status'] != 'New_entry'].iterrows():
        c, h = cur.loc[r.ci], hist.loc[int(r['HIST CSV Row']) - 2]
        rel = ref_relation(c.rc, h.rc)
        ed = DamerauLevenshtein.distance(c.rc, h.rc)
        amt_eq, tx_eq = c.cents == h.cents, c['Transaction Date'] == h['Transaction Date']
        ratio = abs(c.cents - h.cents) / max(c.cents, h.cents, 1)
        cr_style = bool(re.search(r'(?:^|[\s/\-])CR$|CREDIT', c.Reference.upper()))
        batch = max(c.batch, h.batch) >= 3
        # a typo (1 edit) or a prefix/suffix added to the same reference (2 edits, one contains the other)
        typo_like = ed <= 1 or (ed == 2 and (c.rc in h.rc or h.rc in c.rc))
        if rel == 'identical':
            if amt_eq and tx_eq: v = '1 Confirmed duplicate'
            elif amt_eq or (ratio <= 0.01 and tx_eq): v = '2 Probable duplicate'
            else: v = '4 Likely not a duplicate (same reference, different amount)'
        elif cr_style or (amt_eq and tx_eq and (rel == 'sequential' or batch)):
            v = '5 Probably legitimate (consecutive refs / credit-note ref / batch of identical charges)'
        elif amt_eq and tx_eq and typo_like and (c.Code == h.Code or canon(c.Name) == canon(h.Name)):
            v = '3 Possible duplicate (similar reference, same amount and invoice date)'
        else:
            v = '6 Likely false positive (different invoice, similar reference)'
        n_i, n_c = inv.get((c.Division, c.rc, c.cents), 0), crd.get((c.Division, c.rc, c.cents), 0)
        credited = '' if rel != 'identical' else ('Yes - offset by credit' if n_c > 0 and n_c >= n_i - 1 else 'No - still open')
        rows.append({
            'Current CSV Row': r['Current CSV Row'], 'HIST CSV Row': int(r['HIST CSV Row']),
            'Verdict': v, 'Match_Status': r.Match_Status, 'Test': re.match(r'T\d\w*', r.Match_Reason).group(0),
            'Division': c.Division, 'Code': c.Code, 'Name': c.Name,
            'Reference': c.Reference, 'Amount': c['External Value'], 'Invoice Date': c['Transaction Date'],
            'Due': c.Due, 'Txn No': c['Transaction Number'], 'Outstanding': c.Outstanding, 'Status': c.Status,
            'HIST Code': h.Code, 'HIST Name': h.Name, 'HIST Reference': h.Reference, 'HIST Amount': h['External Value'],
            'HIST Invoice Date': h['Transaction Date'], 'HIST Due': h.Due, 'HIST Txn No': h['Transaction Number'],
            'HIST Period': f"{h['Period Year']}-{int(h['Period Month']):02d}", 'HIST Outstanding': h.Outstanding,
            'HIST Status': h.Status, 'Reference relation': rel, 'Same supplier code': c.Code == h.Code,
            'Same amount': amt_eq, 'Same invoice date': tx_eq,
            'Already credited?': credited, 'Credit rows / invoice rows (same ref+amount)': f'{n_c} / {n_i}' if rel == 'identical' else '',
            'Tool reason': r.Match_Reason})
    return pd.DataFrame(rows).sort_values(['Verdict', 'Division', 'Code', 'Reference'], ignore_index=True)


def load_inputs():
    """Full records, credit counts and the tool's output (with the current row index `ci`)."""
    cur, hist = load_full_records()
    inv, crd = load_credits()
    a = pd.read_excel(os.path.join(RESULTS, 'audit_results_all.xlsx'), dtype={'Reference': str, 'HIST Reference': str})
    a['ci'] = a['Current CSV Row'] - 2
    cur['status'] = a.sort_values('ci')['Match_Status'].values
    return a, cur, hist, inv, crd


def main():
    a, cur, hist, inv, crd = load_inputs()
    res = classify_flagged(a, cur, hist, inv, crd)

    # ---- recall: duplicates the tool may have missed (New_entry rows) ----
    new = cur[cur.status == 'New_entry']
    m1 = new.merge(hist[['Division', 'Code', 'rc']].drop_duplicates(), on=['Division', 'Code', 'rc'])
    m2 = new.merge(hist[['Division', 'rc', 'cents']].drop_duplicates(), on=['Division', 'rc', 'cents'])
    m3 = new.merge(hist[['Division', 'Code', 'cents', 'Transaction Date', 'rc']].drop_duplicates(),
                   on=['Division', 'Code', 'cents', 'Transaction Date'], suffixes=('', '_h'))
    m3 = m3[m3.rc != m3.rc_h]
    m4 = new.merge(hist[['rc', 'cents', 'Division']].drop_duplicates(), on=['rc', 'cents'], suffixes=('', '_h'))
    m4 = m4[m4.Division != m4.Division_h]
    recall = pd.DataFrame([
        ('Same supplier + same reference as a history row', len(m1)),
        ('Same reference + same amount in the same division (any supplier)', len(m2)),
        ('Same supplier + invoice date + amount, different reference', m3['Transaction Number'].nunique()),
        ('Same reference + amount in a DIFFERENT division (not compared by the run)', len(m4)),
    ], columns=['Check on New_entry rows', 'Rows found'])

    by_v = pd.crosstab(res['Verdict'], res['Test'], margins=True, margins_name='Total').reset_index()
    cred = res[res.Verdict.str[0].isin(['1', '2'])].groupby(['Verdict', 'Already credited?']).size().rename('Rows').reset_index()
    exact_open = res[(res.Match_Status == 'Exact_match') & res['Already credited?'].str.startswith('No')]
    with pd.ExcelWriter(os.path.join(RESULTS, 'review_assessment.xlsx')) as xw:
        by_v.to_excel(xw, sheet_name='Verdicts', index=False)
        cred.to_excel(xw, sheet_name='Credited or open', index=False)
        recall.to_excel(xw, sheet_name='Missed duplicates check', index=False)
        res[res.Match_Status == 'Exact_match'].to_excel(xw, sheet_name='Exact matches', index=False)
        res[res.Verdict.str[0].isin(['1', '2', '3'])].to_excel(xw, sheet_name='Review list (1-3)', index=False)
        res.to_excel(xw, sheet_name='All flagged', index=False)
    print(by_v.to_string(index=False)); print(); print(cred.to_string(index=False)); print()
    print(recall.to_string(index=False)); print()
    print('Exact matches NOT offset by a credit:'); print(exact_open[['Division', 'Code', 'Name', 'Reference', 'Amount', 'Outstanding', 'HIST Outstanding']].to_string(index=False))


if __name__ == '__main__':
    main()
