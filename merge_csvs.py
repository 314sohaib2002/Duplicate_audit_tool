"""Merge every CSV in a folder into a single CSV.

All input files are expected to share the same columns. Files are streamed
row by row, so memory use stays flat regardless of total size.

Usage:
    python merge_csvs.py
    python merge_csvs.py "C:/path/to/folder" -o merged.csv --no-source-column
"""
import argparse
import csv
import sys
from pathlib import Path

DEFAULT_FOLDER = Path(r"C:\Users\703397288\repos\DuplicateAuditTool\DAT-pinewood")
DEFAULT_OUTPUT_NAME = "merged_all.csv"
SOURCE_COLUMN = "Source File"


def merge(folder: Path, output: Path, add_source: bool) -> None:
    files = sorted(
        p for p in folder.glob("*.csv") if p.resolve() != output.resolve()
    )
    if not files:
        sys.exit(f"No .csv files found in {folder}")

    output.parent.mkdir(parents=True, exist_ok=True)
    header = None
    total_rows = 0

    # utf-8-sig on read strips the BOM each source file starts with; on write it
    # adds a single BOM so Excel opens the merged file with correct encoding.
    with open(output, "w", newline="", encoding="utf-8-sig") as out_f:
        writer = csv.writer(out_f)

        for path in files:
            with open(path, newline="", encoding="utf-8-sig") as in_f:
                reader = csv.reader(in_f)
                file_header = next(reader, None)
                if file_header is None:
                    print(f"  skipped (empty file): {path.name}")
                    continue

                if header is None:
                    header = file_header
                    writer.writerow(header + [SOURCE_COLUMN] if add_source else header)
                elif file_header != header:
                    sys.exit(
                        f"Column mismatch in {path.name}\n"
                        f"  expected: {header}\n"
                        f"  found:    {file_header}"
                    )

                rows = 0
                for row in reader:
                    writer.writerow(row + [path.name] if add_source else row)
                    rows += 1

                total_rows += rows
                print(f"  {rows:>9,} rows  {path.name}")

    print(f"\nMerged {total_rows:,} rows from {len(files)} files -> {output}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", nargs="?", type=Path, default=DEFAULT_FOLDER)
    parser.add_argument("-o", "--output", type=Path, help="output CSV path")
    parser.add_argument(
        "--no-source-column",
        action="store_true",
        help=f"don't append a '{SOURCE_COLUMN}' column",
    )
    args = parser.parse_args()

    output = args.output or args.folder / "merged" / DEFAULT_OUTPUT_NAME
    merge(args.folder, output, add_source=not args.no_source_column)


if __name__ == "__main__":
    main()
