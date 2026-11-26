from pathlib import Path
import pandas as pd

folder = Path(r"C:\Users\703397288\repos\DuplicateAuditTool\DAT-pinewood")
in_dir = folder / "deduplicated"                           # output of the dedupe step
out_file = folder / "merged" / "merged_invoices_selected_columns.csv"
out_file.parent.mkdir(exist_ok=True)

COLUMNS = ["Code", "Name", "Period Month", "Period Year", "Division", "Reference", "External Value", "Due"]

frames = []
for path in sorted(in_dir.glob("*.csv")):
    part = pd.read_csv(path, usecols=COLUMNS, dtype=str, keep_default_na=False, encoding="utf-8-sig")[COLUMNS]
    frames.append(part)
    print(f"{len(part):>9,} rows  {path.name}")

df = pd.concat(frames, ignore_index=True)
df.to_csv(out_file, index=False, encoding="utf-8-sig")
print(f"\n{df.shape[0]:,} rows x {df.shape[1]} columns -> {out_file}")
