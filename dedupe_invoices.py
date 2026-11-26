from pathlib import Path
import pandas as pd

folder = Path(r"C:\Users\703397288\repos\DuplicateAuditTool\DAT-pinewood")
out_dir = folder / "deduplicated"            # cleaned files, same names as the originals
removed_dir = folder / "removed_duplicates"  # rows dropped as reference duplicates, for review
out_dir.mkdir(exist_ok=True)
removed_dir.mkdir(exist_ok=True)

CATEGORY = "Invoice"
TN = "Transaction Number"
# Rows with the same Reference are duplicates. [] compares references across ALL suppliers;
# use ["Code"] to only count a repeat when it is from the same supplier.
REFERENCE_SCOPE = []
# The only columns that differ between rows of the same transaction (audit-trail lines);
# their distinct values are joined with " | " instead of being lost.
JOIN_COLS = ["Narrative Added By", "Narrative", "Route Action Date", "Route", "Route Action", "Route User"]


def join_unique(values):
    return " | ".join(dict.fromkeys(v for v in values if v != ""))


for path in sorted(folder.glob("*.csv")):
    df = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")

    # 1) Invoices only
    invoices = df[df["Transaction Category"] == CATEGORY]

    # 2) One row per Transaction Number (first row kept, audit-trail columns joined)
    if invoices.empty:
        by_tn = df.iloc[0:0]
    else:
        agg = {c: "first" for c in df.columns if c != TN}
        agg.update({c: join_unique for c in JOIN_COLS})
        by_tn = invoices.groupby(TN, sort=False, as_index=False).agg(agg)[df.columns]

    # 3) One row per Reference (first occurrence kept; blank references are never treated as duplicates)
    ref = by_tn["Reference"].str.strip().str.upper()
    key_cols = [by_tn[c] for c in REFERENCE_SCOPE] + [ref]
    is_dup = ref.ne("") & pd.concat(key_cols, axis=1).duplicated()
    kept = by_tn[~is_dup]
    removed = by_tn[is_dup].copy()
    removed["Duplicate Of Transaction Number"] = by_tn[TN].groupby(key_cols).transform("first")[is_dup]

    assert kept[TN].is_unique and (kept["Transaction Category"] == CATEGORY).all()
    kept.to_csv(out_dir / path.name, index=False, encoding="utf-8-sig")
    removed.to_csv(removed_dir / path.name, index=False, encoding="utf-8-sig")
    print(
        f"{len(df):>8,} rows -> {len(invoices):>8,} invoice -> {len(by_tn):>7,} unique TN "
        f"-> {len(kept):>7,} kept (-{len(removed):,} ref dups)  {path.name}"
    )
