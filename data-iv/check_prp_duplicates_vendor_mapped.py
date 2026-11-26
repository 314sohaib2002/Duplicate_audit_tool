"""Apply the ISP-to-PRP vendor lookup and rerun the two existing audits.

Run with python data-iv/check_prp_duplicates_vendor_mapped.py.
Adjusted current workbooks go to structured_data_vendor_mapped.
Reports go to duplicate_check_results_vendor_mapped.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path

from openpyxl import Workbook, load_workbook

import check_prp_duplicates as audit


HERE = Path(__file__).resolve().parent
MAPPING_FILE = HERE / "202605-Cutover_PRP_Vendor Mapping_ISP.xlsx"
CURRENT_OUT = HERE / "structured_data_vendor_mapped"
RESULT_OUT = HERE / "duplicate_check_results_vendor_mapped"
CURRENT_FILES = {
    "open": "ISP_MIR6_open_invoices_structured.xlsx",
    "posted": "Posted_ISP_May_to_now_structured.xlsx",
}
LABELS = {"open": "ISP open", "posted": "ISP posted"}


@dataclass(frozen=True)
class VendorMapping:
    prp_code: str
    source_row: int


def read_mapping() -> dict[str, list[VendorMapping]]:
    mapping: dict[str, list[VendorMapping]] = defaultdict(list)
    workbook = load_workbook(MAPPING_FILE, read_only=True, data_only=True)
    try:
        sheet = workbook["Sheet1"]
        rows = sheet.iter_rows(values_only=True)
        headers = next(rows)
        isp_column = headers.index("Vendor ISP")
        prp_column = headers.index("Vendor PRP")
        for row_number, values in enumerate(rows, 2):
            isp = audit.text_value(values[isp_column])
            prp = audit.text_value(values[prp_column])
            if not isp and not prp:
                continue
            if not isp or not prp:
                raise ValueError(f"Mapping row {row_number} has a blank vendor code")
            mapping[isp.casefold()].append(VendorMapping(prp, row_number))
    finally:
        workbook.close()
    return dict(mapping)


def map_current(current: list[audit.Invoice],
                mapping: dict[str, list[VendorMapping]]) -> list[audit.Invoice]:
    mapped = []
    for item in current:
        entries = mapping.get(item.vendor.casefold())
        # Exact VLOOKUP returns the first matching row in workbook order.
        vendor = entries[0].prp_code if entries else item.vendor
        mapped.append(replace(item, vendor=vendor))
    return mapped


def write_current(source: str, original: list[audit.Invoice],
                  mapped: list[audit.Invoice]) -> None:
    filename = CURRENT_FILES[source]
    workbook = load_workbook(HERE / "structured_data" / filename)
    try:
        sheet = workbook["Data"]
        headers = tuple(cell.value for cell in sheet[1])
        expected_headers = ("Vendor code", "Reference", "Document Date",
                            "Amount in doc. curr.")
        if headers != expected_headers or sheet.max_row != len(original) + 1:
            raise ValueError(f"{filename} does not have the expected invoice layout")
        rows = sheet.iter_rows(min_row=2, max_col=4)
        for row_number, (cells, before, after) in enumerate(zip(rows, original, mapped), 2):
            values = tuple(cell.value for cell in cells)
            if (audit.text_value(values[0]) != before.vendor
                    or audit.text_value(values[1]) != before.reference
                    or values[2].date() != before.document_date
                    or audit.cents_value(values[3], filename, row_number) != before.cents):
                raise ValueError(f"{filename} row {row_number} differs from the source invoice")
            cell = cells[0]
            cell.value = after.vendor
            cell.data_type = "s"
            cell.number_format = "@"
        workbook.save(CURRENT_OUT / filename)
    finally:
        workbook.close()
    print(f"Saved adjusted current data: {CURRENT_OUT / filename}", flush=True)


def write_mapping_report(current: dict[str, list[audit.Invoice]],
                         mapping: dict[str, list[VendorMapping]],
                         historical: list[audit.Invoice]) -> dict[str, dict[str, int]]:
    workbook = Workbook()
    workbook.remove(workbook.active)
    summary = audit.new_sheet(
        workbook, "Summary",
        ("Current dataset", "Current invoice rows", "Mapped rows", "Changed rows",
         "Unmapped rows", "Unmapped vendor codes", "Rows with multiple historical codes",
         "Selected historical code absent from PRP rows"),
        (25, 24, 20, 20, 20, 26, 39, 48),
    )
    headers = (
        "Current dataset", "Original ISP vendor code", "Adjusted vendor code",
        "Current invoice rows", "Lookup status", "Selected mapping source row",
        "All historical PRP codes", "All mapping source rows", "Selected code present in PRP",
    )
    widths = (25, 28, 26, 24, 38, 31, 40, 30, 34)
    all_codes = audit.new_sheet(workbook, "All vendor codes", headers, widths)
    unmapped = audit.new_sheet(workbook, "Unmapped vendor codes", headers, widths)
    multiple = audit.new_sheet(workbook, "Multiple historical codes", headers, widths)
    historical_codes = {item.vendor for item in historical}
    stats_by_source = {}
    for source, invoices in current.items():
        counts = Counter(item.vendor for item in invoices)
        stats = dict(current_rows=len(invoices), mapped_rows=0, changed_rows=0,
                     unmapped_rows=0, unmapped_codes=0, multiple_rows=0,
                     absent_history_rows=0)
        for vendor, count in sorted(counts.items()):
            entries = mapping.get(vendor.casefold(), [])
            historical_options = list(dict.fromkeys(entry.prp_code for entry in entries))
            selected = entries[0].prp_code if entries else vendor
            status = "Mapped"
            if not entries:
                status = "Unmapped, original code retained"
                stats["unmapped_rows"] += count
                stats["unmapped_codes"] += 1
            else:
                stats["mapped_rows"] += count
                if selected != vendor:
                    stats["changed_rows"] += count
                if selected not in historical_codes:
                    stats["absent_history_rows"] += count
                if len(historical_options) > 1:
                    status = "Mapped, first historical code selected"
                    stats["multiple_rows"] += count
            values = (
                LABELS[source], vendor, selected, count, status,
                entries[0].source_row if entries else None,
                ", ".join(historical_options),
                ", ".join(str(entry.source_row) for entry in entries),
                "Yes" if selected in historical_codes else "No",
            )
            targets = [all_codes]
            if not entries:
                targets.append(unmapped)
            if len(historical_options) > 1:
                targets.append(multiple)
            for sheet in targets:
                sheet.append(values)
                audit.set_format(sheet, sheet.max_row, (2, 3, 7, 8), "text")
        summary.append((LABELS[source], *stats.values()))
        stats_by_source[source] = stats
        print(f"Vendor lookup for {LABELS[source]}: {stats}", flush=True)
    for sheet in workbook:
        audit.finish(sheet)
    workbook.save(RESULT_OUT / "Vendor_mapping_check.xlsx")
    return stats_by_source


def write_readme(results: list[dict[str, object]],
                 stats: dict[str, dict[str, int]]) -> None:
    lines = [
        "# Duplicate checks after mapping current ISP vendor codes to historical PRP codes",
        "",
        "The lookup uses Sheet1 in 202605-Cutover_PRP_Vendor Mapping_ISP.xlsx. "
        "Vendor ISP supplies the lookup key and Vendor PRP supplies the historical code. "
        "The lookup uses exact codes and returns the first matching workbook row. "
        "Codes missing from the mapping retain their original value.",
        "",
        "The adjusted current workbooks are in ../structured_data_vendor_mapped/. "
        "Each contains the original four columns with the vendor code adjusted. "
        "Vendor_mapping_check.xlsx lists every original code, the selected historical code, "
        "mapping source rows, missing codes and codes with multiple historical values.",
        "",
        "| Current dataset | Current rows | Changed vendor rows | Unmapped rows | Exact rows | Potential rows | Potential pairs | No-match rows |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for source, result in zip(("posted", "open"), results):
        lookup = stats[source]
        lines.append(
            f"| {LABELS[source]} | {result['current_rows']:,} | {lookup['changed_rows']:,} "
            f"| {lookup['unmapped_rows']:,} | {result['exact_rows']:,} "
            f"| {result['potential_rows']:,} | {result['potential_pairs']:,} "
            f"| {result['no_match_rows']:,} |")
    lines.extend([
        "",
        "Both comparisons use the existing check_prp_duplicates.py audit rules. "
        "The current vendor code is translated before matching against PRP posted history. "
        "Exact matches require equal vendor code, cleaned reference, document date, "
        "signed amount and currency. Potential matches include supplier-supported "
        "differences in code, amount, date or reference under the existing rules.",
        "",
        "MIR6 signed amounts follow the existing document-type rules. "
        "ISP posted supplier names are inferred using the original ISP codes before "
        "the lookup. Related reversals and supplier identity conflicts have their own "
        "sheets. Invoice counts are distinct current rows and pair counts count every "
        "qualifying historical link. Source row numbers refer to the original extracts.",
        "",
        "Rerun with `python data-iv/check_prp_duplicates_vendor_mapped.py`.",
        "",
    ])
    (RESULT_OUT / "README.md").write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    inputs = [MAPPING_FILE]
    inputs.extend(HERE / spec["file"] for spec in audit.SOURCES.values())
    inputs.extend(HERE / "structured_data" / name for name in CURRENT_FILES.values())
    original_hashes = {path: sha256(path.read_bytes()).hexdigest() for path in inputs}
    mapping = read_mapping()
    print(f"Loaded {len(mapping):,} ISP vendor codes from the mapping workbook", flush=True)
    original = {}
    footers = {}
    for source in ("open", "posted", "prp"):
        print(f"Reading {audit.SOURCES[source]['file']}", flush=True)
        original[source], footers[source] = audit.read_source(source)
    if footers["open"]:
        raise ValueError(f"Unexpected MIR6 footer rows: {footers['open']}")
    original["posted"] = audit.infer_posted_names(original["posted"], original["open"])
    CURRENT_OUT.mkdir(parents=True, exist_ok=True)
    RESULT_OUT.mkdir(parents=True, exist_ok=True)
    stats = write_mapping_report(
        {source: original[source] for source in CURRENT_FILES}, mapping, original["prp"])
    previous_output = audit.OUT
    audit.OUT = RESULT_OUT
    try:
        results = []
        for source in ("posted", "open"):
            current = map_current(original[source], mapping)
            write_current(source, original[source], current)
            print(f"Running {LABELS[source]} vs PRP posted", flush=True)
            pairs = audit.audit(current, original["prp"])
            result = audit.write_case(
                f"ISP_{source}_vs_PRP_posted.xlsx", f"{LABELS[source]} vs PRP posted",
                current, original["prp"], pairs, footers[source], footers["prp"])
            results.append(result)
            print({key: value for key, value in result.items() if key != "totals"}, flush=True)
        audit.write_overview(results)
        write_readme(results, stats)
    finally:
        audit.OUT = previous_output
    for path, digest in original_hashes.items():
        if sha256(path.read_bytes()).hexdigest() != digest:
            raise RuntimeError(f"Input workbook changed during the run: {path}")
    print(f"Verified input workbook hashes. Reports saved to {RESULT_OUT}", flush=True)


if __name__ == "__main__":
    main()
