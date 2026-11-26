"""Audit both current ISP extracts against the posted PRP history.

Run: python data-iv/check_prp_duplicates.py
The three source workbooks are read only. Results are written to
data-iv/duplicate_check_results/.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from difflib import SequenceMatcher
from pathlib import Path
import re
import unicodedata

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


HERE = Path(__file__).resolve().parent
OUT = HERE / "duplicate_check_results"
MONEY_FORMAT = '#,##0.00;[Red]-#,##0.00'
HEADER_FILL = PatternFill("solid", fgColor="17365D")
HEADER_FONT = Font(bold=True, color="FFFFFF")


def canonical(value: str) -> str:
    text = unicodedata.normalize("NFKC", value).upper()
    return re.sub(r"[^A-Z0-9]", "", text)


def text_value(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, (int, float)) and float(value).is_integer():
        return str(int(value))
    return str(value).strip()


def cents_value(value: object, file: str, row: int) -> int:
    try:
        amount = Decimal(str(value).replace(",", ""))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{file} row {row}: invalid amount {value!r}") from exc
    scaled = amount * 100
    if not amount.is_finite() or scaled != scaled.to_integral_value():
        raise ValueError(f"{file} row {row}: amount is not exact to cents")
    return int(scaled)


@dataclass(frozen=True)
class Invoice:
    row: int
    vendor: str
    reference: str
    document_date: date
    cents: int
    currency: str
    document_type: str
    document_number: str
    name: str = ""
    name_source: str = ""

    @property
    def ref_key(self) -> str:
        return canonical(self.reference)

    @property
    def name_key(self) -> str:
        return canonical(self.name)

    @property
    def amount(self) -> Decimal:
        return Decimal(self.cents) / 100


@dataclass(frozen=True)
class Pair:
    current: Invoice
    historical: Invoice
    category: str
    rule: str
    reason: str


SOURCES = {
    "open": {
        "file": "ISP MIR6 open invoices.xlsx", "header": 1,
        "columns": {"vendor": 1, "reference": 6, "date": 4, "amount": 7,
                    "currency": 9, "type": 10, "document": 2, "name": 3},
        "headings": {1: "Vendor Code", 6: "Reference", 4: "Document Date",
                     7: "Gross Invoice Amount", 10: "Document Type"},
    },
    "posted": {
        "file": "Posted data ISP May to till now.xlsx", "header": 7,
        "columns": {"vendor": 2, "reference": 4, "date": 7, "amount": 10,
                    "currency": 11, "type": 5, "document": 3, "name": None},
        "headings": {2: "Vendor Code", 4: "Reference", 7: "Document Date",
                     10: "Amount in Doc. Curr."},
    },
    "prp": {
        "file": "Posted data till april PRP.xlsx", "header": 1,
        "columns": {"vendor": 1, "reference": 6, "date": 10, "amount": 16,
                    "currency": 17, "type": 8, "document": 7, "name": 3},
        "headings": {1: "Vendor Code", 6: "Reference", 10: "Document Date",
                     16: "Amount in doc. curr."},
    },
}


def read_source(source: str) -> tuple[list[Invoice], int]:
    spec = SOURCES[source]
    path = HERE / spec["file"]
    before = (path.stat().st_size, path.stat().st_mtime_ns)
    workbook = load_workbook(path, read_only=True, data_only=True)
    sheet = workbook.active
    header = spec["header"]
    columns = spec["columns"]
    for column, expected in spec["headings"].items():
        actual = sheet.cell(header, column).value
        if actual != expected:
            raise ValueError(f"{path.name}: expected {expected!r} in header row "
                             f"{header}, column {column}; found {actual!r}")
    records: list[Invoice] = []
    footer_rows = 0
    for row_number, values in enumerate(sheet.iter_rows(min_row=header + 1, values_only=True),
                                        header + 1):
        def get(field: str) -> object:
            column = columns[field]
            return values[column - 1] if column else None

        vendor = text_value(get("vendor"))
        if not vendor:
            if text_value(get("reference")) or text_value(get("date")):
                raise ValueError(f"{path.name} row {row_number}: invoice has no vendor code")
            footer_rows += 1
            continue
        reference = text_value(get("reference"))
        raw_date = get("date")
        currency = text_value(get("currency")).upper()
        document_type = text_value(get("type")).upper()
        if not reference or not currency or not document_type:
            raise ValueError(f"{path.name} row {row_number}: required field is blank")
        if isinstance(raw_date, datetime):
            document_date = raw_date.date()
        elif isinstance(raw_date, date):
            document_date = raw_date
        else:
            raise ValueError(f"{path.name} row {row_number}: invalid document date")
        cents = cents_value(get("amount"), path.name, row_number)
        if source == "open":
            if cents <= 0:
                raise ValueError(f"{path.name} row {row_number}: MIR6 gross amount is not positive")
            cents = cents if document_type in {"K2", "K5"} else -cents
        name = text_value(get("name"))
        records.append(Invoice(
            row=row_number, vendor=vendor, reference=reference,
            document_date=document_date, cents=cents, currency=currency,
            document_type=document_type, document_number=text_value(get("document")),
            name=name, name_source="source workbook" if name else "",
        ))
    workbook.close()
    after = (path.stat().st_size, path.stat().st_mtime_ns)
    if before != after:
        raise RuntimeError(f"{path.name} changed while being read")
    return records, footer_rows


def infer_posted_names(posted: list[Invoice], opened: list[Invoice]) -> list[Invoice]:
    by_code: dict[str, dict[str, str]] = defaultdict(dict)
    for item in opened:
        by_code[item.vendor][item.name_key] = item.name
    names = {code: next(iter(variants.values())) for code, variants in by_code.items()
             if len(variants) == 1 and "" not in variants}
    return [replace(item, name=names[item.vendor],
                    name_source="MIR6 open invoice with same vendor code")
            if item.vendor in names else item for item in posted]


def name_conflict(current: Invoice, history: Invoice) -> bool:
    return bool(current.name_key and history.name_key
                and current.name_key != history.name_key)


def identity_supported(current: Invoice, history: Invoice,
                       linked_codes: set[tuple[str, str]]) -> bool:
    if name_conflict(current, history):
        return False
    return (current.vendor == history.vendor
            or bool(current.name_key and current.name_key == history.name_key)
            or (current.vendor, history.vendor) in linked_codes)


def small_numeric_sequence(left: str, right: str) -> bool:
    """Detect nearby invoice numbers even if the changing digits have a suffix."""
    if left == right:
        return False
    prefix = 0
    while prefix < min(len(left), len(right)) and left[prefix] == right[prefix]:
        prefix += 1
    suffix = 0
    while (suffix < min(len(left) - prefix, len(right) - prefix)
           and left[-suffix - 1] == right[-suffix - 1]):
        suffix += 1
    a = left[prefix:len(left) - suffix if suffix else len(left)]
    b = right[prefix:len(right) - suffix if suffix else len(right)]
    return (a.isdigit() and b.isdigit() and sorted(a) != sorted(b)
            and 0 < abs(int(a) - int(b)) <= 100)


def audit(current: list[Invoice], history: list[Invoice]) -> dict[str, list[Pair]]:
    by_ref: dict[str, list[Invoice]] = defaultdict(list)
    by_name_signature: dict[tuple[str, date, int, str], list[Invoice]] = defaultdict(list)
    for item in history:
        if item.ref_key:
            by_ref[item.ref_key].append(item)
        if item.name_key:
            by_name_signature[(item.name_key, item.document_date,
                               item.cents, item.currency)].append(item)

    # A matching invoice signature can establish that the two systems use
    # different vendor codes for a supplier. A known name conflict cannot.
    linked_codes: set[tuple[str, str]] = set()
    for item in current:
        for previous in by_ref[item.ref_key]:
            if (item.document_date == previous.document_date
                    and item.cents == previous.cents
                    and item.currency == previous.currency
                    and not name_conflict(item, previous)):
                linked_codes.add((item.vendor, previous.vendor))

    pairs: dict[str, list[Pair]] = defaultdict(list)
    seen: set[tuple[int, int]] = set()

    def add(item: Invoice, previous: Invoice, category: str,
            rule: str, reason: str) -> None:
        pair_id = (item.row, previous.row)
        if pair_id not in seen:
            pairs[category].append(Pair(item, previous, category, rule, reason))
            seen.add(pair_id)

    for item in current:
        if item.ref_key:
            for previous in by_ref[item.ref_key]:
                if item.currency != previous.currency:
                    continue
                same_date = item.document_date == previous.document_date
                same_cents = item.cents == previous.cents
                if same_date and same_cents:
                    if item.vendor == previous.vendor:
                        add(item, previous, "Exact_match", "All fields equal",
                            "Vendor code, cleaned reference, date, signed amount and currency agree")
                    elif name_conflict(item, previous):
                        add(item, previous, "Identity_conflict", "Supplier names conflict",
                            "Reference, date and signed amount agree, but known supplier names differ")
                    else:
                        evidence = ("supplier names agree" if item.name_key
                                    else "current supplier name unavailable")
                        add(item, previous, "Potential_duplicate", "Vendor code differs",
                            "Cleaned reference, date, signed amount and currency agree; "
                            f"vendor code differs; {evidence}")
                    continue
                if not same_date:
                    if (same_cents
                            and abs((item.document_date - previous.document_date).days) <= 30
                            and identity_supported(item, previous, linked_codes)):
                        add(item, previous, "Potential_duplicate", "Document date differs",
                            "Same supplier, cleaned reference, signed amount and currency; "
                            "document dates differ by at most 30 days")
                    continue
                if (item.cents != 0 and item.cents == -previous.cents):
                    if name_conflict(item, previous):
                        add(item, previous, "Identity_conflict", "Supplier names conflict",
                            "Reference and date agree and amounts have opposite signs, "
                            "but known supplier names differ")
                    elif identity_supported(item, previous, linked_codes):
                        add(item, previous, "Related_reversal", "Opposite-sign amount",
                            "Same supplier, cleaned reference, date and absolute amount; "
                            "sign is opposite")
                    continue
                if (item.cents * previous.cents > 0
                        and identity_supported(item, previous, linked_codes)):
                    add(item, previous, "Potential_duplicate", "Amount differs",
                        "Same supplier, cleaned reference, date and currency; signed amount differs")

        # Different references need stronger evidence: an identical supplier
        # name, date, signed amount, currency, and a long shared reference core.
        if not item.name_key:
            continue
        signature = (item.name_key, item.document_date, item.cents, item.currency)
        for previous in by_name_signature[signature]:
            a, b = item.ref_key, previous.ref_key
            if a == b or min(len(a), len(b)) < 10 or small_numeric_sequence(a, b):
                continue
            shared = SequenceMatcher(None, a, b, autojunk=False).find_longest_match().size
            if shared >= 10 and shared / min(len(a), len(b)) >= 0.8:
                add(item, previous, "Potential_duplicate", "Reference variant",
                    f"Supplier name, date, signed amount and currency agree; "
                    f"references share {shared} consecutive characters")

    for group in pairs.values():
        group.sort(key=lambda pair: (pair.current.row, pair.historical.row))
    for category in ("Exact_match", "Potential_duplicate", "Related_reversal",
                     "Identity_conflict"):
        pairs.setdefault(category, [])
    return pairs


def new_sheet(workbook: Workbook, title: str, headers: tuple[str, ...],
              widths: tuple[int, ...]) -> object:
    sheet = workbook.create_sheet(title)
    sheet.append(headers)
    sheet.freeze_panes = "A2"
    sheet.sheet_view.showGridLines = False
    sheet.row_dimensions[1].height = 30
    for number, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(number)].width = width
        cell = sheet.cell(1, number)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(wrap_text=True, vertical="center")
    return sheet


def set_format(sheet: object, row: int, columns: tuple[int, ...], kind: str) -> None:
    for column in columns:
        cell = sheet.cell(row, column)
        if kind == "date":
            cell.number_format = "yyyy-mm-dd"
        elif kind == "money":
            cell.number_format = MONEY_FORMAT
        elif kind == "text":
            cell.data_type = "s"
            cell.number_format = "@"


def finish(sheet: object) -> None:
    sheet.auto_filter.ref = f"A1:{get_column_letter(sheet.max_column)}{sheet.max_row}"


PAIR_HEADERS = (
    "Current source row", "PRP source row", "Current vendor code", "PRP vendor code",
    "Current reference", "PRP reference", "Current document date", "PRP document date",
    "Current amount in doc. curr.", "PRP amount in doc. curr.",
    "Current currency", "PRP currency", "Current document type", "PRP document type",
    "Current document number", "PRP document number", "Current supplier name",
    "Current name source", "PRP supplier name", "Rule", "Reason",
)
PAIR_WIDTHS = (18, 17, 20, 18, 30, 30, 20, 20, 25, 25, 18, 17, 20,
               20, 27, 27, 34, 39, 34, 27, 90)


def pair_sheet(workbook: Workbook, title: str, pairs: list[Pair]) -> None:
    sheet = new_sheet(workbook, title, PAIR_HEADERS, PAIR_WIDTHS)
    for row_number, pair in enumerate(pairs, 2):
        c, h = pair.current, pair.historical
        sheet.append((
            c.row, h.row, c.vendor, h.vendor, c.reference, h.reference,
            c.document_date, h.document_date, c.amount, h.amount,
            c.currency, h.currency, c.document_type, h.document_type,
            c.document_number, h.document_number, c.name, c.name_source,
            h.name, pair.rule, pair.reason,
        ))
        set_format(sheet, row_number, (3, 4, 5, 6, 11, 12, 13, 14, 15, 16,
                                       17, 18, 19, 20, 21), "text")
        set_format(sheet, row_number, (7, 8), "date")
        set_format(sheet, row_number, (9, 10), "money")
    finish(sheet)


def write_case(filename: str, label: str, current: list[Invoice],
               history: list[Invoice], pairs: dict[str, list[Pair]],
               current_footer: int, history_footer: int) -> dict[str, object]:
    by_row: dict[str, dict[int, list[Pair]]] = {
        category: defaultdict(list) for category in pairs
    }
    for category, group in pairs.items():
        for pair in group:
            by_row[category][pair.current.row].append(pair)
    status_by_row: dict[int, str] = {}
    status_counts = Counter()
    totals: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0, 0, 0])
    priority = ("Exact_match", "Potential_duplicate", "Identity_conflict",
                "Related_reversal")
    for item in current:
        status = next((category for category in priority if by_row[category][item.row]),
                      "No_match")
        status_by_row[item.row] = status
        status_counts[status] += 1
        values = totals[(item.currency, status)]
        values[0] += 1
        values[1] += item.cents
        values[2] += abs(item.cents)
    assert sum(status_counts.values()) == len(current)
    rule_counts = Counter(pair.rule for pair in pairs["Potential_duplicate"])

    workbook = Workbook()
    workbook.remove(workbook.active)
    summary = new_sheet(workbook, "Summary", ("Metric", "Value", "Details"),
                        (42, 22, 95))
    metrics = [
        ("Comparison", label, "PRP posted is historical"),
        ("Current invoice rows", len(current), "Currency totals excluded"),
        ("PRP historical invoice rows", len(history), "Currency totals excluded"),
        ("Current footer totals excluded", current_footer, "Not invoice rows"),
        ("PRP footer totals excluded", history_footer, "Not invoice rows"),
        ("Exact match current rows", status_counts["Exact_match"],
         "Vendor, cleaned reference, document date, signed cents and currency agree"),
        ("Potential duplicate current rows", status_counts["Potential_duplicate"],
         "Candidate invoices for review"),
        ("Potential duplicate pairs", len(pairs["Potential_duplicate"]),
         "All qualifying current-to-PRP links"),
        ("Potential pairs: vendor code differs", rule_counts["Vendor code differs"],
         "Reference, date, signed amount and currency agree"),
        ("Potential pairs: amount differs", rule_counts["Amount differs"],
         "Supplier identity, reference, date and currency agree"),
        ("Potential pairs: document date differs", rule_counts["Document date differs"],
         "Supplier identity, reference, signed amount and currency agree"),
        ("Potential pairs: reference variant", rule_counts["Reference variant"],
         "Supplier name, date, signed amount and currency agree"),
        ("Related reversal current rows", status_counts["Related_reversal"],
         "Opposite-sign invoice links, not counted as duplicates"),
        ("Related reversal pairs", len(pairs["Related_reversal"]),
         "Opposite-sign invoice links"),
        ("Supplier identity conflict current rows", status_counts["Identity_conflict"],
         "Known supplier names differ, not counted as duplicates"),
        ("Supplier identity conflict pairs", len(pairs["Identity_conflict"]),
         "May include more than one PRP row per current row"),
        ("No match current rows", status_counts["No_match"],
         "No duplicate or other review signal under these rules"),
    ]
    for metric in metrics:
        summary.append(metric)
    finish(summary)

    currency_sheet = new_sheet(workbook, "By currency",
                               ("Currency", "Match status", "Current rows",
                                "Signed current amount", "Absolute current amount"),
                               (18, 27, 19, 26, 26))
    for row_number, (currency, status) in enumerate(sorted(totals), 2):
        count, signed, absolute = totals[(currency, status)]
        currency_sheet.append((currency, status, count,
                               Decimal(signed) / 100, Decimal(absolute) / 100))
        set_format(currency_sheet, row_number, (4, 5), "money")
    finish(currency_sheet)

    current_headers = (
        "Current source row", "Vendor code", "Reference", "Document Date",
        "Amount in doc. curr.", "Currency", "Document Type", "Document Number",
        "Supplier name if available", "Name source", "Match status",
        "Exact pair count", "Potential pair count", "PRP source rows", "Other review flag",
    )
    all_sheet = new_sheet(
        workbook, "All current invoices", current_headers,
        (19, 18, 31, 20, 25, 17, 20, 27, 34, 39, 27, 18, 22, 33, 39),
    )
    fills = {
        "Exact_match": PatternFill("solid", fgColor="D9EAD3"),
        "Potential_duplicate": PatternFill("solid", fgColor="FFF2CC"),
        "Identity_conflict": PatternFill("solid", fgColor="F4CCCC"),
        "Related_reversal": PatternFill("solid", fgColor="D9EAF7"),
    }
    for row_number, item in enumerate(current, 2):
        exact = by_row["Exact_match"][item.row]
        potential = by_row["Potential_duplicate"][item.row]
        conflict = by_row["Identity_conflict"][item.row]
        reversal = by_row["Related_reversal"][item.row]
        linked_rows = sorted({pair.historical.row for pair in exact + potential
                              + conflict + reversal})
        flags = []
        if conflict:
            flags.append("Supplier name conflict")
        if reversal:
            flags.append("Opposite-sign record")
        all_sheet.append((
            item.row, item.vendor, item.reference, item.document_date, item.amount,
            item.currency, item.document_type, item.document_number, item.name,
            item.name_source, status_by_row[item.row], len(exact), len(potential),
            ", ".join(map(str, linked_rows)), "; ".join(flags),
        ))
        set_format(all_sheet, row_number, (2, 3, 6, 7, 8, 9, 10, 11, 14, 15), "text")
        set_format(all_sheet, row_number, (4,), "date")
        set_format(all_sheet, row_number, (5,), "money")
        if status_by_row[item.row] in fills:
            all_sheet.cell(row_number, 11).fill = fills[status_by_row[item.row]]
    finish(all_sheet)

    for category, title in (
        ("Exact_match", "Exact matches"),
        ("Potential_duplicate", "Potential matches"),
        ("Related_reversal", "Related reversals"),
        ("Identity_conflict", "Identity conflicts"),
    ):
        pair_sheet(workbook, title, pairs[category])
    workbook.save(OUT / filename)
    return {
        "case": label, "current_rows": len(current), "historical_rows": len(history),
        "exact_rows": status_counts["Exact_match"],
        "potential_rows": status_counts["Potential_duplicate"],
        "potential_pairs": len(pairs["Potential_duplicate"]),
        "vendor_code_pairs": rule_counts["Vendor code differs"],
        "amount_change_pairs": rule_counts["Amount differs"],
        "reference_variant_pairs": rule_counts["Reference variant"],
        "date_change_pairs": rule_counts["Document date differs"],
        "reversal_pairs": len(pairs["Related_reversal"]),
        "identity_conflict_pairs": len(pairs["Identity_conflict"]),
        "no_match_rows": status_counts["No_match"],
        "totals": totals,
    }


def write_overview(results: list[dict[str, object]]) -> None:
    workbook = Workbook()
    workbook.remove(workbook.active)
    sheet = new_sheet(
        workbook, "Two comparisons",
        ("Comparison", "Current rows", "Historical rows", "Exact rows",
         "Potential rows", "Potential pairs", "Vendor-code pairs",
         "Amount-change pairs", "Reference-variant pairs", "Reversal pairs",
         "Name-conflict pairs", "No-match rows"),
        (35, 18, 20, 17, 20, 20, 21, 22, 24, 20, 23, 20),
    )
    for result in results:
        sheet.append((
            result["case"], result["current_rows"], result["historical_rows"],
            result["exact_rows"], result["potential_rows"],
            result["potential_pairs"], result["vendor_code_pairs"],
            result["amount_change_pairs"], result["reference_variant_pairs"],
            result["reversal_pairs"], result["identity_conflict_pairs"],
            result["no_match_rows"],
        ))
    finish(sheet)
    workbook.save(OUT / "Duplicate_check_summary.xlsx")


def write_readme(results: list[dict[str, object]]) -> None:
    posted, opened = results
    content = f"""# Duplicate checks against historical PRP posted invoices

PRP posted is the **historical** dataset in both comparisons. The current datasets are ISP posted ({posted['current_rows']:,} invoice rows) and ISP MIR6 open ({opened['current_rows']:,} invoice rows). The full pair details and a status for every current invoice are in the two case workbooks.

| Current dataset | Strict exact rows | Potential rows | Potential pairs | No-match rows |
| --- | ---: | ---: | ---: | ---: |
| ISP posted | {posted['exact_rows']:,} | {posted['potential_rows']:,} | {posted['potential_pairs']:,} | {posted['no_match_rows']:,} |
| ISP MIR6 open | {opened['exact_rows']:,} | {opened['potential_rows']:,} | {opened['potential_pairs']:,} | {opened['no_match_rows']:,} |

## Rules

- MIR6 gross amounts are positive for document types K2 and K5 and negative for all other types. The two posted datasets keep their original signed amounts. Amounts are compared as integer cents, and currency must agree.
- A **strict exact match** requires equal vendor code, reference after removing case/punctuation differences, document date, signed amount, and currency. Neither case has one.
- A **potential duplicate** is a matching reference, date, signed amount, and currency with a different vendor code, unless known supplier names conflict. It can also be the same supported supplier/reference/date/currency with a different signed amount, or a supported supplier/reference/amount/currency with a date within 30 days. A long, nonsequential reference variant qualifies only when supplier name, date, signed amount and currency also agree.
- ISP posted has no supplier-name column. Where its vendor code appears in MIR6 open, the supplier name is inferred from MIR6 and clearly labelled. The differing known supplier-name pair is listed in `Identity conflicts`, outside the potential count.
- Opposite-sign pairs are listed in `Related reversals`, outside the potential count. Nearby numbered invoice references are not treated as duplicate evidence by themselves.

The `By currency` sheets show signed and absolute current amount totals without adding different currencies together. All counts of invoices are distinct current rows; pair counts may be larger when one current row links to multiple historical rows. Source row numbers refer to the original three workbooks.
"""
    (OUT / "README.md").write_text(content, encoding="utf-8")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    opened, open_footer = read_source("open")
    posted, posted_footer = read_source("posted")
    historical, prp_footer = read_source("prp")
    if open_footer:
        raise ValueError(f"Unexpected MIR6 footer rows: {open_footer}")
    posted = infer_posted_names(posted, opened)

    posted_pairs = audit(posted, historical)
    open_pairs = audit(opened, historical)
    posted_result = write_case(
        "ISP_posted_vs_PRP_posted.xlsx", "ISP posted vs PRP posted",
        posted, historical, posted_pairs, posted_footer, prp_footer,
    )
    open_result = write_case(
        "ISP_open_vs_PRP_posted.xlsx", "ISP open vs PRP posted",
        opened, historical, open_pairs, open_footer, prp_footer,
    )
    results = [posted_result, open_result]
    write_overview(results)
    write_readme(results)
    for result in results:
        print({key: value for key, value in result.items() if key != "totals"})
        for (currency, status), values in sorted(result["totals"].items()):
            if status in {"Exact_match", "Potential_duplicate"}:
                print(currency, status, "rows", values[0],
                      "signed", Decimal(values[1]) / 100,
                      "absolute", Decimal(values[2]) / 100)
    print(f"Wrote results to {OUT}")


if __name__ == "__main__":
    main()
