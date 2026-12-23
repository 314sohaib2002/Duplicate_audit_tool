"""Review tick boxes, history update and time-stamped saving.

The processor tests run in-process. The window test drives the real Tk window in a
child process (sys.exit on close would otherwise end the test run) and also proves
that closing the window still ends the program.
"""

import json
import re
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path

import pandas as pd

SOURCE_DIR = Path(__file__).resolve().parents[1] / "DuplicateAuditTool_source"
sys.path.insert(0, str(SOURCE_DIR))
from dat_v2_process import (  # noqa: E402
    DuplicateAuditProcessor, timestamp_now, unique_path, updated_history_filename)

HISTORY = pd.DataFrame({
    "Vendor_ID": ["V101", "V202", "V303", "V404", "V505"],
    "Vendor_Name": ["Acme Tools Ltd", "Beta Paper Ltd", "Gamma Parts Ltd", "Delta Foods Ltd", "Epsilon Print Ltd"],
    "Invoice_Number": ["INV-100001", "INV-200002", "INV-300003", "INV-400004", "INV-500005"],
    "Amount": [100.0, 200.0, 300.0, 400.0, 500.0],
    "Date": ["2026-01-13", "2026-01-14", "2026-01-15", "2026-01-16", "2026-01-17"],
})
# 1 exact duplicate, 4 possible duplicates, 2 new records.
CURRENT = pd.DataFrame({
    "Vendor_ID": ["V101", "V202", "V303", "V404", "V505", "X999", "X998"],
    "Vendor_Name": ["Acme Tools Ltd", "Beta Paper Ltd", "Gamma Parts Ltd", "Delta Foods Ltd",
                    "Epsilon Print Ltd", "Other Company", "Another Co"],
    "Invoice_Number": ["INV-100001", "INV-200002", "INV-3O0003", "INV-400004-A", "INV-500005",
                       "NEW-777001", "NEW-888002"],
    "Amount": [100.0, 200.0, 300.0, 400.0, 500.0, 97.0, 12.5],
    "Date": ["2026-01-13", "2026-01-20", "2026-01-15", "2026-01-16", "2026-02-17",
             "2026-02-14", "2026-02-15"],
})


def audited_processor():
    processor = DuplicateAuditProcessor(db_path=":memory:")
    processor.history_df = HISTORY.copy()
    processor.current_df = CURRENT.copy()
    processor.set_key_columns(list(HISTORY.columns))
    processor.process_data()
    return processor


class NamingTests(unittest.TestCase):
    def test_timestamp_is_date_and_time_and_file_name_safe(self):
        self.assertEqual(timestamp_now(datetime(2026, 12, 22, 14, 5, 9)), "2026-12-22_14-05-09")
        self.assertRegex(timestamp_now(), r"^\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}$")

    def test_updated_history_filename(self):
        stamp = "2026-12-22_14-05-09"
        self.assertEqual(updated_history_filename(r"C:\data\history.xlsx", stamp),
                         "history_2026-12-22_14-05-09_updated.xlsx")
        self.assertEqual(updated_history_filename("/x/history.csv", stamp),
                         "history_2026-12-22_14-05-09_updated.csv")
        # Old Excel formats cannot be written, so they come back as .xlsx.
        self.assertTrue(updated_history_filename("history.xls", stamp).endswith(".xlsx"))
        self.assertTrue(updated_history_filename("history.xlsb", stamp).endswith(".xlsx"))
        self.assertEqual(updated_history_filename(None, stamp), "history_2026-12-22_14-05-09_updated.xlsx")

    def test_a_previous_stamp_is_replaced_not_stacked(self):
        name = updated_history_filename("history_2026-12-01_09-00-00_updated.xlsx", "2026-12-22_14-05-09")
        self.assertEqual(name, "history_2026-12-22_14-05-09_updated.xlsx")

    def test_unique_path_never_overwrites(self):
        with tempfile.TemporaryDirectory() as folder:
            first = unique_path(str(Path(folder) / "a.xlsx"))
            Path(first).write_text("x")
            second = unique_path(str(Path(folder) / "a.xlsx"))
            Path(second).write_text("x")
            third = unique_path(str(Path(folder) / "a.xlsx"))
            self.assertEqual([Path(p).name for p in (first, second, third)],
                             ["a.xlsx", "a_2.xlsx", "a_3.xlsx"])


class HistoryUpdateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.processor = audited_processor()
        cls.potential = cls.processor.potential_duplicate_indices()

    def test_fixture_has_all_three_kinds(self):
        self.assertEqual(self.processor.get_match_counts(), (1, 4, 2))

    def test_default_adds_only_new_records(self):
        updated = self.processor.build_updated_history()
        self.assertEqual(len(updated), len(HISTORY) + 2)
        self.assertEqual(list(updated.columns), list(HISTORY.columns))

    def test_ticked_possible_duplicates_are_added_after_the_new_records_in_file_order(self):
        ticked = [self.potential[0], self.potential[2]]
        updated = self.processor.build_updated_history(include_potential=ticked)
        self.assertEqual(len(updated), len(HISTORY) + 2 + 2)
        self.assertEqual(list(updated.columns), list(HISTORY.columns))
        self.assertNotIn("Match_Status", updated.columns)
        new_ids = [int(i) for i in self.processor.get_results_by_status("New_entry").index]
        expected = CURRENT.loc[sorted(set(ticked) | set(new_ids)), "Invoice_Number"].tolist()
        self.assertEqual(updated.iloc[len(HISTORY):]["Invoice_Number"].tolist(), expected)

    def test_unticked_possible_duplicates_are_left_out(self):
        updated = self.processor.build_updated_history(include_potential=[self.potential[0]])
        added = updated.iloc[len(HISTORY):]
        self.assertEqual(len(added), 2 + 1)                  # 2 new records + the 1 ticked
        # Compare whole rows: some invoice numbers also exist in the history itself.
        left_out = CURRENT.loc[self.potential[1:]].to_dict("records")
        self.assertFalse([row for row in left_out if row in added.to_dict("records")])

    def test_exact_matches_and_unknown_ids_can_never_be_added(self):
        exact_id = int(self.processor.get_results_by_status("Exact_match").index[0])
        updated = self.processor.build_updated_history(include_potential=[exact_id, 9999])
        self.assertEqual(len(updated), len(HISTORY) + 2)

    def test_original_history_is_not_modified(self):
        before = len(self.processor.history_df)
        self.processor.build_updated_history(include_potential=self.potential)
        self.assertEqual(len(self.processor.history_df), before)

    def test_review_log_records_every_decision(self):
        ticked = [self.potential[1]]
        log = self.processor.build_review_log(ticked, reviewed_at=datetime(2026, 12, 22, 14, 5, 9), reviewed_by="tester")
        self.assertEqual(len(log), 4)
        self.assertEqual(sorted(log["Reviewer_Decision"].value_counts().to_dict().items()),
                         [("Added to history", 1), ("Disregarded", 3)])
        self.assertEqual(set(log["Reviewed_At"]), {"2026-12-22 14:05:09"})
        self.assertEqual(set(log["Reviewed_By"]), {"tester"})
        self.assertNotIn("Top_K_Indices", log.columns)

    def test_save_results_uses_the_given_base_name_and_returns_the_paths(self):
        with tempfile.TemporaryDirectory() as folder:
            written = self.processor.save_results(folder, base_name="audit_results_2026-12-22_14-05-09")
            names = sorted(Path(p).name for p in written)
            self.assertEqual(names, [
                "audit_results_2026-12-22_14-05-09_Exact_match.xlsx",
                "audit_results_2026-12-22_14-05-09_New_entry.xlsx",
                "audit_results_2026-12-22_14-05-09_Potential_duplicate.xlsx",
                "audit_results_2026-12-22_14-05-09_all.xlsx"])
            self.assertTrue(all(Path(p).exists() for p in written))


WINDOW_SCRIPT = r'''
import json, re, sys, tkinter as tk
from pathlib import Path
import pandas as pd

source, work, ext, history_json, current_json = sys.argv[1:6]
sys.path.insert(0, source)
import DAT_v2_ui
from DAT_v2_ui import DuplicateAuditApp

work = Path(work)
out_dir = work / "out"; out_dir.mkdir()
history = pd.read_json(history_json); current = pd.read_json(current_json)
history["Date"] = history["Date"].astype(str).str[:10]; current["Date"] = current["Date"].astype(str).str[:10]
history_path = work / ("history." + ext)
if ext == "csv": history.to_csv(history_path, index=False)
else: history.to_excel(history_path, index=False)
current.to_csv(work / "current.csv", index=False)

messages = []
DAT_v2_ui.filedialog.askdirectory = lambda **kw: str(out_dir)
DAT_v2_ui.messagebox.askyesno = lambda title, msg, **kw: (messages.append([title, msg]), title != "Use the updated history?")[1]
DAT_v2_ui.messagebox.showinfo = lambda title, msg, **kw: messages.append([title, msg])
DAT_v2_ui.messagebox.showerror = lambda title, msg, **kw: messages.append(["ERROR " + title, msg])

root = tk.Tk()
root.geometry("1220x900+3000+0")      # real layout, but off the visible screen
app = DuplicateAuditApp(root)
app.processor.engine.db_path = str(work / "audit.db")
report = {"errors": []}

def step(name, fn):
    try: fn()
    except BaseException as exc:
        report["errors"].append(name + ": " + repr(exc))

def load():
    app.history_path_var.set('"' + str(history_path) + '"')      # pasted paths come with quotes
    app.load_history_data()
    # Loading runs in the background: the screen must show it straight away.
    report["loading_text"] = app.history_status_label.cget("text")
    report["run_disabled_while_loading"] = app.run_button.instate(["disabled"])
    report["browse_disabled_while_loading"] = app._file_widgets["history"]["browse"].instate(["disabled"])
    app.current_path_var.set(str(work / "current.csv")); app.load_current_data()
    root.after(50, wait_for_loaded)

def wait_for_loaded():
    if app._loading:
        root.after(50, wait_for_loaded); return
    step("loaded", loaded)

def loaded():
    report["key_columns"] = list(app.processor.key_columns)
    report["status_labels"] = [app.history_status_label.cget("text"), app.current_status_label.cget("text")]
    app.process_data()
    report["run_button_disabled_while_running"] = app.run_button.instate(["disabled"])
    root.after(50, wait_for_results)

def wait_for_results():
    if app._worker_thread.is_alive() or app.card_vars["New_entry"].get() == "-":
        root.after(50, wait_for_results); return
    step("review", review)
    root.after(0, lambda: root.tk.call("after", 0, root.protocol("WM_DELETE_WINDOW")))

def real_click(item):
    tv = app._review_tv
    x, y, w, h = tv.bbox(item, "#1")
    tv.event_generate("<Button-1>", x = x + w // 2, y = y + h // 2)
    root.update()

def review():
    report["cards"] = {k: v.get() for k, v in app.card_vars.items()}
    report["tabs"] = [app.results_notebook.tab(t, "text") for t in app.results_notebook.tabs()]
    report["selected_tab"] = app.results_notebook.tab(app.results_notebook.select(), "text")
    report["run_button_enabled_after"] = not app.run_button.instate(["disabled"])
    root.update()
    items = list(app._review_items.items())
    report["potential_rows"] = len(items)
    report["initially_ticked"] = len(app._review_checked)
    # Real mouse click on the tick box of rows 1 and 3.
    real_click(items[0][1]); real_click(items[2][1])
    report["after_two_clicks"] = sorted(app._review_checked)
    report["glyphs"] = [app._review_tv.set(i, app.CHECK_COL_NAME) for _, i in items]
    real_click(items[2][1])                               # untick again
    report["after_untick"] = sorted(app._review_checked)
    app.tick_all(True); report["tick_all"] = len(app._review_checked)
    app.tick_all(False); report["untick_all"] = len(app._review_checked)
    app._set_review_checked(items[0][0], True); app._set_review_checked(items[3][0], True)
    report["ticked_ids"] = sorted(app._review_checked)
    report["counter"] = app.review_count_var.get()
    app.update_history()
    app.save_results()
    app.update_history()                                  # a second update must not overwrite the first
    report["messages"] = messages
    report["files"] = sorted(p.name for p in out_dir.iterdir())
    updated = sorted(p for p in out_dir.iterdir() if "_updated" in p.name)
    report["updated_rows"] = []
    for p in updated:
        frame = pd.read_csv(p) if p.suffix == ".csv" else pd.read_excel(p)
        report["updated_rows"].append([p.name, len(frame), sorted(frame["Invoice_Number"].tolist()[len(history):])])
    log = sorted(p for p in out_dir.iterdir() if p.name.startswith("review_decisions"))
    report["log"] = [] if not log else pd.read_excel(log[0])[["Invoice_Number", "Reviewer_Decision"]].values.tolist()
    report["log_columns"] = [] if not log else list(pd.read_excel(log[0]).columns)
    report["original_history_rows"] = len(pd.read_csv(history_path) if ext == "csv" else pd.read_excel(history_path))

def finish_report():
    print("REPORT" + json.dumps(report, default=str), flush=True)

import atexit; atexit.register(finish_report)
root.after(200, lambda: step("load", load))
root.mainloop()
raise AssertionError("Close handler returned without sys.exit")
'''


class WindowWorkflowTests(unittest.TestCase):
    def run_window(self, ext):
        with tempfile.TemporaryDirectory() as work:
            child = subprocess.run(
                [sys.executable, "-c", WINDOW_SCRIPT, str(SOURCE_DIR), work, ext,
                 HISTORY.to_json(), CURRENT.to_json()],
                capture_output=True, text=True, timeout=120)
            self.assertEqual(child.returncode, 0, child.stdout + child.stderr)   # window close ends the program
            self.assertNotIn("Traceback", child.stderr, child.stderr)
            line = [l for l in child.stdout.splitlines() if l.startswith("REPORT")][-1]
            return json.loads(line[len("REPORT"):])

    def check(self, ext):
        r = self.run_window(ext)
        self.assertEqual(r["errors"], [], r["errors"])
        # step 2 picks every shared column on its own; pasted quoted paths work
        self.assertEqual(r["key_columns"], list(HISTORY.columns))
        self.assertEqual(r["status_labels"], ["\u2714 Loaded: 5 records", "\u2714 Loaded: 7 records"])
        self.assertTrue(r["loading_text"].startswith("Loading..."), r["loading_text"])
        self.assertTrue(r["run_disabled_while_loading"])
        self.assertTrue(r["browse_disabled_while_loading"])
        self.assertTrue(r["run_button_disabled_while_running"])
        self.assertTrue(r["run_button_enabled_after"])
        # results: cards, tab titles with counts, and the review tab is opened for the user
        self.assertEqual(r["cards"], {"Exact_match": "1", "Potential_duplicate": "4", "New_entry": "2"})
        self.assertIn("Possible duplicates - please review (4)", r["tabs"])
        self.assertEqual(r["selected_tab"], "Possible duplicates - please review (4)")
        # tick boxes: all unticked by default; a real mouse click toggles; tick/untick all work
        self.assertEqual((r["potential_rows"], r["initially_ticked"]), (4, 0))
        self.assertEqual(len(r["after_two_clicks"]), 2)
        self.assertEqual(r["glyphs"].count("\u2611"), 2)
        self.assertEqual(len(r["after_untick"]), 1)
        self.assertEqual((r["tick_all"], r["untick_all"]), (4, 0))
        self.assertEqual(len(r["ticked_ids"]), 2)
        self.assertEqual(r["counter"], "2 of 4 ticked - these will be added to your history")
        # files: time-stamped names, nothing overwritten, original history untouched
        stamp = r"\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}"
        files = r["files"]
        out_ext = ext
        updated = [f for f in files if f.endswith("_updated." + out_ext) or "_updated_2." in f]
        self.assertEqual(len(updated), 2, files)
        self.assertRegex(updated[0], rf"^history_{stamp}_updated(_2)?\.{out_ext}$")
        self.assertEqual(len(set(updated)), 2)
        self.assertEqual(len([f for f in files if f.startswith("review_decisions_")]), 2, files)
        for kind in ("all", "Exact_match", "Potential_duplicate", "New_entry"):
            self.assertEqual(len([f for f in files if re.fullmatch(rf"audit_results_{stamp}_{kind}\.xlsx", f)]), 1, files)
        self.assertEqual(r["original_history_rows"], 5)
        # content: 5 history + 2 new + the 2 ticked = 9 rows; unticked ones are not in the file
        self.assertEqual(r["updated_rows"][0][1], 9)
        added = r["updated_rows"][0][2]
        self.assertEqual(len(added), 4)
        self.assertEqual({"NEW-777001", "NEW-888002"} - set(added), set())
        decisions = dict(r["log"])
        self.assertEqual(sorted(decisions.values()).count("Added to history"), 2)
        self.assertEqual(sorted(decisions.values()).count("Disregarded"), 2)
        self.assertTrue({"Reviewer_Decision", "Reviewed_At", "Reviewed_By"} <= set(r["log_columns"]))
        titles = [m[0] for m in r["messages"]]
        self.assertIn("Update the history?", titles)
        self.assertIn("Results saved", titles)
        self.assertIn("History updated", titles)
        self.assertFalse([t for t in titles if t.startswith("ERROR")], r["messages"])
        # the second update warns that one was already saved
        confirms = [m[1] for m in r["messages"] if m[0] == "Update the history?"]
        self.assertNotIn("already saved", confirms[0])
        self.assertIn("already saved", confirms[1])

    def test_csv_history(self):
        self.check("csv")

    def test_excel_history(self):
        self.check("xlsx")


LOADING_SCRIPT = r'''
import json, sys, time, tkinter as tk
from pathlib import Path
import pandas as pd

source, work, mode = sys.argv[1:4]
sys.path.insert(0, source)
import DAT_v2_ui
from DAT_v2_ui import DuplicateAuditApp

work = Path(work)
good = work / "good.csv"
pd.DataFrame({"Invoice_Number": ["A1", "A2"], "Amount": [1.0, 2.0]}).to_csv(good, index=False)
empty = work / "empty.csv"; empty.write_text("")
messages = []
DAT_v2_ui.messagebox.showerror = lambda title, msg, **kw: messages.append([title, msg])

root = tk.Tk()
root.geometry("1220x900+3000+0")      # real layout, but off the visible screen
app = DuplicateAuditApp(root)
widgets = app._file_widgets["history"]
report = {"mode": mode}
texts = set()
ticks = [0]

if mode in ("responsive", "close_during_load"):
    seconds = 2.5 if mode == "responsive" else 30.0
    original = app.processor._read_dataframe
    def slow_read(path):
        time.sleep(seconds)          # stands in for a big file
        return original(path)
    app.processor._read_dataframe = slow_read

def close():
    root.tk.call("after", 0, root.protocol("WM_DELETE_WINDOW"))

def snapshot_controls(prefix):
    report[prefix + "_bar_shown"] = widgets["bar"].winfo_manager() == "grid"
    report[prefix + "_entry_disabled"] = widgets["entry"].instate(["disabled"])
    report[prefix + "_browse_disabled"] = widgets["browse"].instate(["disabled"])
    report[prefix + "_run_disabled"] = app.run_button.instate(["disabled"])
    report[prefix + "_text"] = app.history_status_label.cget("text")

def wait():
    texts.add(app.history_status_label.cget("text"))
    ticks[0] += 1                    # only counts if the window keeps running while the file loads
    if app._loading:
        root.after(20, wait); return
    report["ticks_during_load"] = ticks[0]
    report["texts"] = sorted(texts)
    snapshot_controls("after")
    report["rows"] = None if app.processor.history_df is None else len(app.processor.history_df)
    close()

def start():
    root.update()
    path = {"missing_file": work / "nope.csv", "bad_file": empty}.get(mode, good)
    app.history_path_var.set(str(path))
    t0 = time.monotonic()
    app.load_history_data()
    report["call_returned_in"] = round(time.monotonic() - t0, 3)      # must not wait for the file
    snapshot_controls("during")
    if mode == "close_during_load":
        root.after(300, close)
    elif mode == "missing_file":
        snapshot_controls("after"); report["loading_after_call"] = bool(app._loading); close()
    else:
        wait()

import atexit
atexit.register(lambda: print("REPORT" + json.dumps({**report, "messages": messages}), flush=True))
root.after(200, start)
root.mainloop()
raise AssertionError("Close handler returned without sys.exit")
'''


class FileLoadingTests(unittest.TestCase):
    def run_child(self, mode):
        with tempfile.TemporaryDirectory() as work:
            started = time.monotonic()
            child = subprocess.run(
                [sys.executable, "-c", LOADING_SCRIPT, str(SOURCE_DIR), work, mode],
                capture_output=True, text=True, timeout=90)
            elapsed = time.monotonic() - started
        self.assertEqual(child.returncode, 0, child.stdout + child.stderr)
        self.assertNotIn("Traceback", child.stderr, child.stderr)
        line = [l for l in child.stdout.splitlines() if l.startswith("REPORT")][-1]
        return json.loads(line[len("REPORT"):]), elapsed

    def test_window_stays_responsive_and_shows_progress_while_a_file_loads(self):
        r, _ = self.run_child("responsive")
        self.assertLess(r["call_returned_in"], 0.5)                 # the click does not wait for the file
        self.assertTrue(r["during_text"].startswith("Loading..."), r["during_text"])
        self.assertTrue(r["during_bar_shown"])
        self.assertTrue(r["during_entry_disabled"] and r["during_browse_disabled"])
        self.assertTrue(r["during_run_disabled"])
        # The window kept running for the whole 2.5 s load (a frozen window gets ~0 ticks).
        self.assertGreater(r["ticks_during_load"], 40, r["ticks_during_load"])
        self.assertTrue([t for t in r["texts"] if t in ("Loading... 1 s", "Loading... 2 s")], r["texts"])
        self.assertEqual(r["after_text"], "\u2714 Loaded: 2 records")
        self.assertFalse(r["after_bar_shown"])
        self.assertFalse(r["after_entry_disabled"] or r["after_browse_disabled"])
        self.assertFalse(r["after_run_disabled"])
        self.assertEqual(r["rows"], 2)

    def test_closing_the_window_while_a_file_is_loading_still_ends_the_program(self):
        r, elapsed = self.run_child("close_during_load")
        self.assertTrue(r["during_text"].startswith("Loading..."))
        self.assertLess(elapsed, 20)          # the file would take 30 s; the program must not wait for it

    def test_a_missing_file_gets_a_clear_message_and_nothing_is_left_loading(self):
        r, _ = self.run_child("missing_file")
        self.assertEqual(r["during_text"], "File not found")
        self.assertFalse(r["loading_after_call"])
        self.assertFalse(r["after_run_disabled"])
        self.assertEqual([m[0] for m in r["messages"]], ["History file not found"])

    def test_a_file_that_cannot_be_read_gets_a_clear_message_and_the_screen_recovers(self):
        r, _ = self.run_child("bad_file")
        self.assertEqual(r["after_text"], "Could not open this file")
        self.assertFalse(r["after_bar_shown"])
        self.assertFalse(r["after_entry_disabled"] or r["after_browse_disabled"] or r["after_run_disabled"])
        self.assertEqual([m[0] for m in r["messages"]], ["Could not open your history file"])
        self.assertIsNone(r["rows"])


STRICT_SCRIPT = r'''
import json, sys, tkinter as tk

sys.path.insert(0, sys.argv[1])
import DAT_v2_ui
from DAT_v2_ui import DuplicateAuditApp

def entries(menu):
    found = {}
    for i in range(menu.index("end") + 1):
        try: found[menu.entrycget(i, "label")] = i
        except tk.TclError: pass          # the tear-off entry has no label
    return found

root = tk.Tk()
root.geometry("1220x900+3000+0")          # real layout, but off the visible screen
app = DuplicateAuditApp(root)
menubar = root.nametowidget(root.cget("menu"))
settings = menubar.nametowidget(menubar.entrycget(entries(menubar)["Settings"], "menu"))
strict_entry = [i for label, i in entries(settings).items() if label.startswith("Strict mode")][0]
report = {
    "constant": DAT_v2_ui.STRICT_MODE_DEFAULT,
    "box_ticked_at_start": bool(app.strict_var.get()),
    "engine_strict_at_start": bool(app.processor.engine.strict),
}
settings.invoke(strict_entry)             # tick the box
report["box_ticked_after_click"] = bool(app.strict_var.get())
report["engine_strict_after_click"] = bool(app.processor.engine.strict)
settings.invoke(strict_entry)             # untick it again
report["engine_strict_after_second_click"] = bool(app.processor.engine.strict)
root.destroy()
print("REPORT" + json.dumps(report), flush=True)
'''


class StrictModeDefaultTests(unittest.TestCase):
    def test_the_window_starts_with_strict_mode_off_and_the_settings_box_still_switches_it(self):
        child = subprocess.run([sys.executable, "-c", STRICT_SCRIPT, str(SOURCE_DIR)],
                               capture_output=True, text=True, timeout=90)
        self.assertEqual(child.returncode, 0, child.stdout + child.stderr)
        self.assertNotIn("Traceback", child.stderr, child.stderr)
        line = [l for l in child.stdout.splitlines() if l.startswith("REPORT")][-1]
        r = json.loads(line[len("REPORT"):])
        self.assertIs(r["constant"], False)
        self.assertFalse(r["box_ticked_at_start"])
        self.assertFalse(r["engine_strict_at_start"])              # what the audit really runs with
        self.assertTrue(r["box_ticked_after_click"])
        self.assertTrue(r["engine_strict_after_click"])
        self.assertFalse(r["engine_strict_after_second_click"])


if __name__ == "__main__":
    unittest.main()
