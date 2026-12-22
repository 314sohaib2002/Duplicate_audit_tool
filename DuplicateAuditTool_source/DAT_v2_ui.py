'''
DAT_v2_ui.py
------------
Tkinter UI for the SQL-based Duplicate Audit Tool (v2).

Same look & feel as the previous tool (DAT_25052026/DAT_ui.py), with:
    - the click-through history detail popup: double-click any result row
      (or select + "View History Match") to see the CURRENT record side by
      side with the MATCHED HISTORY record(s)
    - NO cloud / API configuration — the engine is fully offline
    - persistent SQL history cache (Settings > Reset History Cache)
    - "Why was this flagged?" — every flagged row carries a human-readable
      Match_Reason, shown in the table and in the detail popup
    - Settings > Preview Column Roles shows how the auto-classifier
      interpreted the selected columns (identifier / amount / date / ...)

Run:  python DAT_v2_ui.py
'''
import os
import ast
import queue
import sys
import threading
from concurrent.futures import CancelledError
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import matplotlib.pyplot as plt
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure
from dat_v2_process import DuplicateAuditProcessor

class DuplicateAuditApp:
    '''Tkinter front-end for the v2 audit tool.'''
    VIEW_COL_NAME = 'View_History_Match'
    TABS = [
        ('Exact Matches', 'Exact_match'),
        ('Potential Duplicates', 'Potential_duplicate'),
        ('New Entries', 'New_entry')]

    def __init__(self, root):
        self.root = root
        self.root.title('Duplicate Audit Tool v2 (offline / SQL)')
        self.root.geometry('1280x860')
        self._cancel_event = threading.Event()
        self._worker_thread = None
        self._ui_updates = queue.Queue()
        self.processor = DuplicateAuditProcessor(status_callback = self._on_status, progress_callback = self._on_progress, strict = True, cancel_event = self._cancel_event)
        self._treeview_row_map = { }
        self.create_menu()
        self.create_frames()
        self.setup_data_upload_frame()
        self.setup_column_selection_frame()
        self.setup_process_frame()
        self.setup_results_frame()
        self.setup_status_bar()
        self.root.after(50, self._drain_ui_updates)
        self.root.protocol('WM_DELETE_WINDOW', self.on_close)

    def on_close(self):
        if self._cancel_event.is_set():
            return
        self._cancel_event.set()
        # Allow normal cleanup first; force exit if another thread keeps us alive.
        backstop = threading.Timer(5.0, os._exit, args = (0,))
        backstop.daemon = True
        backstop.start()
        try:
            try:
                if self._worker_thread is not None:
                    self._worker_thread.join(timeout = 1.0)
                plt.close('all')
            finally:
                try:
                    self.root.quit()
                finally:
                    self.root.destroy()
        finally:
            sys.exit(0)

    def _schedule_ui_update(self, callback):
        if not self._cancel_event.is_set():
            self._ui_updates.put(callback)

    def _drain_ui_updates(self):
        # Only the main thread touches Tk, including scheduling callbacks.
        if self._cancel_event.is_set():
            return
        # Keep polling even if a callback raises and Tk reports its exception.
        self.root.after(50, self._drain_ui_updates)
        for _ in range(100):
            if self._cancel_event.is_set():
                return
            try:
                callback = self._ui_updates.get_nowait()
            except queue.Empty:
                break
            callback()

    def create_menu(self):
        menubar = tk.Menu(self.root)
        settings_menu = tk.Menu(menubar, tearoff = False)
        settings_menu.add_command(label = 'Preview Column Roles...', command = self.preview_column_roles)
        settings_menu.add_separator()
        settings_menu.add_command(label = 'Reset History Cache (SQL)', command = self.reset_history_cache)
        menubar.add_cascade(label = 'Settings', menu = settings_menu)
        help_menu = tk.Menu(menubar, tearoff = False)
        help_menu.add_command(label = 'About', command = self._show_about)
        menubar.add_cascade(label = 'Help', menu = help_menu)
        self.root.config(menu = menubar)

    def _show_about(self):
        messagebox.showinfo('About', 'Duplicate Audit Tool v2\n\nFully offline duplicate-payment detection:\n  - SQL multi-pass blocking (persistent history cache)\n  - canonical + fuzzy invoice-number forensics\n  - audit test battery T1-T6 with explainable reasons\n\nNo cloud, no API keys, no embeddings.\n© 2026')

    def preview_column_roles(self):
        text = self.processor.preview_column_roles()
        win = tk.Toplevel(self.root)
        win.title('Column Classification Preview')
        win.geometry('640x420')
        win.transient(self.root)
        txt = tk.Text(win, wrap = 'none', font = ('Consolas', 9))
        txt.insert('1.0', text)
        txt.config(state = 'disabled')
        txt.pack(fill = tk.BOTH, expand = True, padx = 8, pady = 8)
        ttk.Button(win, text = 'Close', command = win.destroy).pack(pady = 6)

    def reset_history_cache(self):
        if not messagebox.askyesno('Confirm', 'Clear the persistent SQL history cache?\n\nThe next run will re-normalize the history file.'):
            return None

        try:
            self.processor.clear_cache()
            messagebox.showinfo('Done', 'History cache cleared.')
        except Exception as exc:
            messagebox.showerror('Error', f'''Failed to clear cache: {exc}''')

    def create_frames(self):
        self.upload_frame = ttk.LabelFrame(self.root, text = 'Data Upload')
        self.upload_frame.pack(fill = tk.X, padx = 10, pady = 5)
        self.column_frame = ttk.LabelFrame(self.root, text = 'Column Selection')
        self.column_frame.pack(fill = tk.X, padx = 10, pady = 5)
        self.process_frame = ttk.LabelFrame(self.root, text = 'Process Controls')
        self.process_frame.pack(fill = tk.X, padx = 10, pady = 5)
        self.results_frame = ttk.LabelFrame(self.root, text = 'Results')
        self.results_frame.pack(fill = tk.BOTH, expand = True, padx = 10, pady = 5)
        self.status_frame = ttk.Frame(self.root)
        self.status_frame.pack(fill = tk.X, side = tk.BOTTOM, padx = 10, pady = 5)

    def setup_data_upload_frame(self):
        ttk.Label(self.upload_frame, text = 'History Data:').grid(row = 0, column = 0, padx = 5, pady = 5, sticky = 'w')
        self.history_path_var = tk.StringVar()
        ttk.Entry(self.upload_frame, textvariable = self.history_path_var, width = 50).grid(row = 0, column = 1, padx = 5, pady = 5)
        ttk.Button(self.upload_frame, text = 'Browse', command = self.browse_history_file).grid(row = 0, column = 2, padx = 5, pady = 5)
        ttk.Button(self.upload_frame, text = 'Load', command = self.load_history_data).grid(row = 0, column = 3, padx = 5, pady = 5)
        ttk.Label(self.upload_frame, text = 'Current Data:').grid(row = 1, column = 0, padx = 5, pady = 5, sticky = 'w')
        self.current_path_var = tk.StringVar()
        ttk.Entry(self.upload_frame, textvariable = self.current_path_var, width = 50).grid(row = 1, column = 1, padx = 5, pady = 5)
        ttk.Button(self.upload_frame, text = 'Browse', command = self.browse_current_file).grid(row = 1, column = 2, padx = 5, pady = 5)
        ttk.Button(self.upload_frame, text = 'Load', command = self.load_current_data).grid(row = 1, column = 3, padx = 5, pady = 5)

    def setup_column_selection_frame(self):
        select_frame = ttk.Frame(self.column_frame)
        select_frame.pack(fill = tk.BOTH, expand = True, padx = 5, pady = 5)
        ttk.Label(select_frame, text = 'Select columns for matching:').pack(anchor = tk.W, padx = 5, pady = 2)
        lb_frame = ttk.Frame(select_frame)
        lb_frame.pack(fill = tk.BOTH, expand = True, padx = 5, pady = 5)
        ysb = ttk.Scrollbar(lb_frame, orient = tk.VERTICAL)
        xsb = ttk.Scrollbar(lb_frame, orient = tk.HORIZONTAL)
        self.column_listbox = tk.Listbox(lb_frame, selectmode = tk.MULTIPLE, exportselection = False, yscrollcommand = ysb.set, xscrollcommand = xsb.set, height = 6, width = 40)
        ysb.config(command = self.column_listbox.yview)
        xsb.config(command = self.column_listbox.xview)
        ysb.pack(side = tk.RIGHT, fill = tk.Y)
        xsb.pack(side = tk.BOTTOM, fill = tk.X)
        self.column_listbox.pack(side = tk.LEFT, fill = tk.BOTH, expand = True)
        btn_frame = ttk.Frame(self.column_frame)
        btn_frame.pack(fill = tk.X, padx = 5, pady = 5)
        ttk.Button(btn_frame, text = 'Select All', width = 10, command = self.select_all_columns).pack(side = tk.LEFT, padx = 3)
        ttk.Button(btn_frame, text = 'Deselect All', width = 10, command = self.deselect_all_columns).pack(side = tk.LEFT, padx = 3)
        ttk.Button(btn_frame, text = 'Save Selection', width = 12, command = self.save_column_selection).pack(side = tk.LEFT, padx = 3)
        ttk.Button(btn_frame, text = 'Preview Roles', width = 12, command = self.preview_column_roles).pack(side = tk.LEFT, padx = 3)

    def setup_process_frame(self):
        ttk.Button(self.process_frame, text = 'Run Audit', command = self.process_data).grid(row = 0, column = 0, padx = 5, pady = 5)
        ttk.Button(self.process_frame, text = 'Save Results', command = self.save_results).grid(row = 0, column = 1, padx = 5, pady = 5)
        ttk.Button(self.process_frame, text = 'Update History', command = self.update_history).grid(row = 0, column = 2, padx = 5, pady = 5)
        ttk.Button(self.process_frame, text = 'Reset History Cache', command = self.reset_history_cache).grid(row = 0, column = 3, padx = 5, pady = 5)
        self.strict_var = tk.BooleanVar(value = True)
        ttk.Checkbutton(self.process_frame, text = 'Strict mode (fewer false positives)', variable = self.strict_var, command = lambda: self.processor.set_strict(self.strict_var.get())).grid(row = 0, column = 4, padx = 5, pady = 5)
        self.progress_var = tk.DoubleVar()
        self.progress_bar = ttk.Progressbar(self.process_frame, variable = self.progress_var, maximum = 100)
        self.progress_bar.grid(row = 1, column = 0, columnspan = 5, padx = 5, pady = 5, sticky = 'we')
        for c in range(5):
            self.process_frame.columnconfigure(c, weight = 1)

    def setup_results_frame(self):
        self.results_notebook = ttk.Notebook(self.results_frame)
        self.results_notebook.pack(fill = tk.BOTH, expand = True)
        self.summary_tab = ttk.Frame(self.results_notebook)
        self.results_notebook.add(self.summary_tab, text = 'Summary')
        self.fig = Figure(figsize = (5, 4))
        self.ax = self.fig.add_subplot(111)
        self.canvas = FigureCanvasTkAgg(self.fig, master = self.summary_tab)
        self.canvas.get_tk_widget().pack(fill = tk.BOTH, expand = True)
        for label, match_type in self.TABS:
            tab = ttk.Frame(self.results_notebook)
            self.results_notebook.add(tab, text = label)
            self.setup_treeview(tab, match_type)

    def setup_treeview(self, parent, match_type):
        outer = ttk.Frame(parent)
        outer.pack(fill = tk.BOTH, expand = True)
        frame = ttk.Frame(outer)
        frame.pack(fill = tk.BOTH, expand = True)
        vsb = ttk.Scrollbar(frame, orient = 'vertical')
        hsb = ttk.Scrollbar(frame, orient = 'horizontal')
        tv = ttk.Treeview(frame, yscrollcommand = vsb.set, xscrollcommand = hsb.set)
        vsb.config(command = tv.yview)
        hsb.config(command = tv.xview)
        vsb.pack(side = tk.RIGHT, fill = tk.Y)
        hsb.pack(side = tk.BOTTOM, fill = tk.X)
        tv.pack(fill = tk.BOTH, expand = True)
        tv.bind('<Double-1>', self._on_treeview_double_click)
        tv.bind('<Return>', self._on_treeview_double_click)
        bar = ttk.Frame(outer)
        bar.pack(fill = tk.X, padx = 5, pady = 4)
        ttk.Label(bar, text = 'Tip: double-click a row (or select it and click the button) to see the matched history entry and WHY it was flagged.', foreground = '#555').pack(side = tk.LEFT)
        ttk.Button(bar, text = 'View History Match', command = (lambda t = tv: self._show_history_for_selection(t))).pack(side = tk.RIGHT)
        setattr(self, f'''{match_type}_treeview''', tv)

    def setup_status_bar(self):
        self.status_var = tk.StringVar(value = 'Ready (offline mode — no API needed)')
        ttk.Label(self.status_frame, textvariable = self.status_var, relief = tk.SUNKEN, anchor = tk.W).pack(fill = tk.X)

    def _on_status(self, message: str):
        # Queue the label update for the Tk main thread.
        try:
            short = message.strip().splitlines()[-1][:160]
            self._schedule_ui_update(lambda m = short: self.status_var.set(m))
        except Exception:
            pass

    def _on_progress(self, value: float):
        # Queue the progress-bar update for the Tk main thread.
        try:
            self._schedule_ui_update(lambda v = value: self.progress_var.set(v))
        except Exception:
            pass

    def update_status(self, message: str):
        self._on_status(message)

    def browse_history_file(self):
        filename = filedialog.askopenfilename(title = 'Select History Data File', filetypes = (('Excel files', '*.xlsx;*.xls'), ('CSV files', '*.csv'), ('All files', '*.*')))
        if filename:
            self.history_path_var.set(filename)

    def browse_current_file(self):
        filename = filedialog.askopenfilename(title = 'Select Current Data File', filetypes = (('Excel files', '*.xlsx;*.xls'), ('CSV files', '*.csv'), ('All files', '*.*')))
        if filename:
            self.current_path_var.set(filename)

    def load_history_data(self):
        path = self.history_path_var.get()
        if not path:
            messagebox.showerror('Error', 'Please select a history data file')
            return None

        try:
            self.processor.load_history_data(path)
            self.update_column_selection()
        except Exception as exc:
            self.update_status(f'''Error loading history data: {exc}''')
            messagebox.showerror('Error', f'''Failed to load history data: {exc}''')

    def load_current_data(self):
        path = self.current_path_var.get()
        if not path:
            messagebox.showerror('Error', 'Please select a current data file')
            return None

        try:
            self.processor.load_current_data(path)
            self.update_column_selection()
        except Exception as exc:
            self.update_status(f'''Error loading current data: {exc}''')
            messagebox.showerror('Error', f'''Failed to load current data: {exc}''')

    def update_column_selection(self):
        self.column_listbox.delete(0, tk.END)
        if not self.processor.both_files_loaded():
            self.column_listbox.insert(tk.END, '(load BOTH history and current files to choose columns)')
            self.column_listbox.itemconfig(0, foreground = 'gray')
            return None
        columns = self.processor.get_available_columns()
        if not columns:
            self.column_listbox.insert(tk.END, '(no columns common to both sheets — check the files)')
            self.column_listbox.itemconfig(0, foreground = 'red')
            self.update_status('No columns are shared between the two files.')
            return None
        for col in columns:
            self.column_listbox.insert(tk.END, col)
        if self.processor.key_columns:
            # Re-apply a previously saved selection, dropping columns that
            # are no longer shared by both sheets.
            self.processor.set_key_columns([c for c in self.processor.key_columns if c in columns])
            for i, col in enumerate(columns):
                if col in self.processor.key_columns:
                    self.column_listbox.select_set(i)
        self.update_status(f'''{len(columns)} column(s) common to both files are available for matching.''')

    def select_all_columns(self):
        if not self.processor.both_files_loaded():
            return None
        self.column_listbox.select_set(0, tk.END)

    def deselect_all_columns(self):
        self.column_listbox.selection_clear(0, tk.END)

    def save_column_selection(self):
        sel = self.column_listbox.curselection()
        if not sel:
            messagebox.showwarning('Warning', 'No columns selected')
            return None
        available = set(self.processor.get_available_columns())
        selected = [self.column_listbox.get(i) for i in sel if self.column_listbox.get(i) in available]
        if not selected:
            messagebox.showwarning('Warning', 'Load both history and current files, then select columns that exist in both sheets.')
            return None
        self.processor.set_key_columns(selected)
        self.update_status(f'''Selected {len(selected)} key columns for matching''')

    def process_data(self):
        if self._cancel_event.is_set() or (self._worker_thread is not None and self._worker_thread.is_alive()):
            return
        if self.processor.history_df is None:
            messagebox.showerror('Error', 'Please load history data first')
            return None
        if self.processor.current_df is None:
            messagebox.showerror('Error', 'Please load current data first')
            return None
        if not self.processor.key_columns:
            messagebox.showerror('Error', 'Please select key columns for matching')
            return None
        self._worker_thread = threading.Thread(target = self._process_data_thread, daemon = True)
        self._worker_thread.start()

    def _process_data_thread(self):
        try:
            self.processor.process_data()
            self._schedule_ui_update(self.update_results_display)
        except CancelledError:
            pass
        except Exception as exc:
            self.update_status(f'''Error processing data: {exc}''')
            # `exc` is unbound once the except block exits, so bind it now.
            self._schedule_ui_update(lambda e = exc: messagebox.showerror('Error', f'''Failed to process data: {e}'''))

    def update_results_display(self):
        result_df = self.processor.result_df
        if result_df is None:
            return None
        self._treeview_row_map.clear()
        front = [
            'Match_Status',
            'Similarity_Score',
            'Match_Reason']
        base_cols = [c for c in result_df.columns if c not in front + [
            self.VIEW_COL_NAME,
            'Top_K_Indices',
            'Top_K_Scores',
            'Matching_History_Index']]
        display_columns = [self.VIEW_COL_NAME] + front + base_cols
        for _label, match_type in self.TABS:
            tv = getattr(self, f'''{match_type}_treeview''')
            for item in tv.get_children():
                tv.delete(item)
            tv['columns'] = display_columns
            tv.column('#0', width = 0, stretch = tk.NO)
            for col in display_columns:
                if col == self.VIEW_COL_NAME:
                    tv.column(col, width = 120, anchor = tk.W, stretch = False)
                    tv.heading(col, text = 'View History Match')
                elif col == 'Match_Reason':
                    tv.column(col, width = 320, anchor = tk.W)
                    tv.heading(col, text = col)
                elif col in ('Match_Status', 'Similarity_Score'):
                    tv.column(col, width = 130, anchor = tk.W)
                    tv.heading(col, text = col)
                else:
                    tv.column(col, width = 110, anchor = tk.W)
                    tv.heading(col, text = col)
            tv.tag_configure('has_match', background = '#EAF6FF')
            tv.tag_configure('suspect', background = '#FFF3E0')
            tv.tag_configure('no_match', background = '#FFFFFF')
            filtered = self.processor.get_results_by_status(match_type)
            row_map = { }
            for result_idx, row in filtered.iterrows():
                indices = self._parse_history_indices(row.get('Matching_History_Index'))
                if indices:
                    short = indices if len(indices) <= 3 else indices[:3] + ['...']
                    view_text = f'''▶ View {short}'''
                    tag = 'suspect' if match_type == 'Potential_duplicate' else 'has_match'
                else:
                    (view_text, tag) = ('', 'no_match')
                values = []
                for col in display_columns:
                    if col == self.VIEW_COL_NAME:
                        values.append(view_text)
                        continue
                    v = row[col] if col in row else ''
                    if col == 'Similarity_Score':
                        try:
                            values.append(f'''{float(v):.4f}''')
                        except Exception:
                            values.append(str(v))
                        continue
                    values.append(str(v))
                item_id = tv.insert('', tk.END, values = values, tags = (tag,))
                row_map[item_id] = int(result_idx)
            self._treeview_row_map[id(tv)] = row_map
        self.update_summary_visualization()

    def update_summary_visualization(self):
        if self.processor.result_df is None:
            return None
        (exact, potential, new) = self.processor.get_match_counts()
        self.ax.clear()
        categories = [
            'Exact_match',
            'Potential_duplicate',
            'New_entry']
        counts = [
            exact,
            potential,
            new]
        colors = [
            '#4CAF50',
            '#FF9800',
            '#2196F3']
        self.ax.bar(categories, counts, color = colors)
        for i, c in enumerate(counts):
            self.ax.text(i, c + 0.1, str(c), ha = 'center')
        self.ax.set_title('Duplicate Audit Summary')
        self.ax.set_ylabel('Count')
        total = sum(counts) or 1
        pct = [f'''{c / total * 100:.1f}%''' for c in counts]
        summary = f'''Total Records: {sum(counts)}\nExact_match: {exact} ({pct[0]})\nPotential_duplicate: {potential} ({pct[1]})\nNew_entry: {new} ({pct[2]})'''
        self.ax.text(0.05, 0.95, summary, transform = self.ax.transAxes, fontsize = 10, verticalalignment = 'top', bbox = dict(boxstyle = 'round', facecolor = 'wheat', alpha = 0.5))
        self.canvas.draw()

    @staticmethod
    def _parse_history_indices(value):
        if value is None:
            return []
        if isinstance(value, (list, tuple)):
            return [int(v) for v in value if v is not None and int(v) >= 0]
        if isinstance(value, str):
            s = value.strip()
            if not s or s == '[]':
                return []
            try:
                parsed = ast.literal_eval(s)
                if isinstance(parsed, (list, tuple)):
                    return [int(v) for v in parsed if int(v) >= 0]
                return [int(parsed)]
            except Exception:
                return []
        try:
            return [int(value)]
        except Exception:
            return []

    def _on_treeview_double_click(self, event):
        self._show_history_for_selection(event.widget)

    def _show_history_for_selection(self, treeview):
        selection = treeview.selection()
        if not selection:
            messagebox.showinfo('No selection', 'Please select a row first.')
            return None
        item_id = selection[0]
        row_map = self._treeview_row_map.get(id(treeview), { })
        result_idx = row_map.get(item_id)
        if result_idx is None or self.processor.result_df is None:
            messagebox.showinfo('Info', 'Could not resolve this row to a result.')
            return None
        result_row = self.processor.result_df.loc[result_idx]
        indices = self._parse_history_indices(result_row.get('Matching_History_Index'))
        extra = [i for i in self._parse_history_indices(result_row.get('Top_K_Indices')) if i not in indices]
        all_indices = indices + extra
        if not all_indices:
            messagebox.showinfo('No history match', 'This row was classified as a NEW ENTRY — there is no matching history record to display.')
            return None
        self._open_history_detail_window(result_row, all_indices)

    def _open_history_detail_window(self, current_row, history_indices):
        win = tk.Toplevel(self.root)
        win.title('Duplicate Detail — current vs history')
        win.geometry('1150x640')
        win.transient(self.root)
        info = ttk.Frame(win)
        info.pack(fill = tk.X, padx = 10, pady = 8)
        status = str(current_row.get('Match_Status', ''))
        try:
            score_str = f'''{float(current_row.get('Similarity_Score', 0)):.4f}'''
        except Exception:
            score_str = str(current_row.get('Similarity_Score', ''))
        ttk.Label(info, text = f'''Match Status: {status}    |    Score: {score_str}    |    Matched history indices: {history_indices}''', font = ('TkDefaultFont', 10, 'bold')).pack(anchor = 'w')
        reason = str(current_row.get('Match_Reason', ''))
        if reason:
            ttk.Label(info, text = f'''Why flagged:  {reason}''', foreground = '#B65C00', wraplength = 1100, font = ('TkDefaultFont', 10)).pack(anchor = 'w', pady = (4, 0))
        paned = ttk.PanedWindow(win, orient = tk.HORIZONTAL)
        paned.pack(fill = tk.BOTH, expand = True, padx = 10, pady = 5)
        left = ttk.LabelFrame(paned, text = 'Current Record')
        paned.add(left, weight = 1)
        self._render_record_table(left, self._row_to_display_dict(current_row))
        right = ttk.LabelFrame(paned, text = 'Matched History Record(s)')
        paned.add(right, weight = 1)
        if len(history_indices) == 1:
            rec = self.processor.get_history_record(history_indices[0])
            if rec is None:
                ttk.Label(right, text = f'''(History index {history_indices[0]} is out of range.)''', foreground = 'red').pack(padx = 10, pady = 10)
            else:
                self._render_record_table(right, {
                    '_history_index': history_indices[0],
                    **rec})
        else:
            nb = ttk.Notebook(right)
            nb.pack(fill = tk.BOTH, expand = True)
            for h_idx in history_indices:
                tab = ttk.Frame(nb)
                label = f'''History #{h_idx}'''
                if h_idx == history_indices[0]:
                    label += ' (best)'
                nb.add(tab, text = label)
                rec = self.processor.get_history_record(h_idx)
                if rec is None:
                    ttk.Label(tab, text = f'''(History index {h_idx} is out of range.)''', foreground = 'red').pack(padx = 10, pady = 10)
                    continue
                self._render_record_table(tab, {
                    '_history_index': h_idx,
                    **rec})
        ttk.Button(win, text = 'Close', command = win.destroy).pack(pady = 8)

    @staticmethod
    def _row_to_display_dict(row):
        internal = {
            'Top_K_Scores',
            'Top_K_Indices',
            'Matching_History_Index'}
        out = { }
        try:
            items = row.items()
        except AttributeError:
            items = dict(row).items()
        for k, v in items:
            if k in internal:
                continue
            out[str(k)] = '' if v is None else v
        return out

    def _render_record_table(self, parent, record_dict):
        frame = ttk.Frame(parent)
        frame.pack(fill = tk.BOTH, expand = True, padx = 4, pady = 4)
        vsb = ttk.Scrollbar(frame, orient = 'vertical')
        hsb = ttk.Scrollbar(frame, orient = 'horizontal')
        tv = ttk.Treeview(frame, columns = ('field', 'value'), show = 'headings', yscrollcommand = vsb.set, xscrollcommand = hsb.set)
        tv.heading('field', text = 'Field')
        tv.heading('value', text = 'Value')
        tv.column('field', width = 180, anchor = 'w', stretch = False)
        tv.column('value', width = 400, anchor = 'w')
        vsb.config(command = tv.yview)
        hsb.config(command = tv.xview)
        vsb.pack(side = tk.RIGHT, fill = tk.Y)
        hsb.pack(side = tk.BOTTOM, fill = tk.X)
        tv.pack(fill = tk.BOTH, expand = True)
        tv.tag_configure('hdr', background = '#F0F0F0', font = ('TkDefaultFont', 9, 'bold'))
        for k, v in record_dict.items():
            tag = 'hdr' if k == '_history_index' else ''
            label = 'History Index' if k == '_history_index' else k
            tv.insert('', tk.END, values = (label, str(v)), tags = (tag,) if tag else ())

    def save_results(self):
        if self.processor.result_df is None:
            messagebox.showerror('Error', 'No results to save')
            return None

        try:
            save_dir = filedialog.askdirectory(title = 'Select Directory to Save Results')
            if not save_dir:
                return None
            self.processor.save_results(save_dir)
            messagebox.showinfo('Success', f'''Results saved to {save_dir}''')
        except Exception as exc:
            self.update_status(f'''Error saving results: {exc}''')
            messagebox.showerror('Error', f'''Failed to save results: {exc}''')

    def update_history(self):
        if self.processor.result_df is None or self.processor.history_df is None:
            messagebox.showerror('Error', 'No results or history data available')
            return None

        try:
            new_entries = self.processor.get_results_by_status('New_entry')
            if new_entries.empty:
                messagebox.showinfo('Info', 'No new entries to add to history')
                return None
            if not messagebox.askyesno('Confirm', f'''Add {len(new_entries)} new entries to history data?'''):
                return None
            updated = self.processor.build_updated_history()
            path = filedialog.asksaveasfilename(title = 'Save Updated History', defaultextension = '.xlsx', filetypes = (('Excel files', '*.xlsx'), ('CSV files', '*.csv'), ('All files', '*.*')))
            if not path:
                return None
            self.processor.write_dataframe(updated, path)
            self.update_status(f'''History updated with {len(new_entries)} new entries and saved to {path}''')
            messagebox.showinfo('Success', f'''History updated with {len(new_entries)} new entries''')
            self.processor.clear_cache()
            if messagebox.askyesno('Load New History', 'Do you want to load the updated history file?'):
                self.history_path_var.set(path)
                self.load_history_data()
                return None
        except Exception as exc:
            self.update_status(f'''Error updating history: {exc}''')
            messagebox.showerror('Error', f'''Failed to update history: {exc}''')


if __name__ == '__main__':
    root = tk.Tk()
    app = DuplicateAuditApp(root)
    root.mainloop()
