'''
DAT_v2_ui.py
------------
Tkinter UI for the SQL-based Duplicate Audit Tool (v2).

Built for people who are not technical: four numbered steps on one screen.

    Step 1  Choose your two files (history = past records, new = records to check)
    Step 2  The tool picks the columns to compare (can be changed if needed)
    Step 3  Run the check
    Step 4  Review the results, tick the possible duplicates that are NOT
            duplicates, then save the results and/or update the history

Behaviour kept from the previous version:
    - the click-through history detail popup: double-click a row (or select it
      and click "Compare with history") to see the NEW record side by side with
      the MATCHED HISTORY record(s) and WHY it was flagged
    - fully offline - no cloud / API configuration
    - persistent SQL history cache (Settings > Reset History Cache)
    - Settings > Preview Column Roles shows how the columns are interpreted
    - closing the window always ends the program (see on_close)

New in this version:
    - possible duplicates carry a tick box: ticked = "not a duplicate, add it
      to my history", unticked = "disregard"
    - Update history appends the NEW records plus the ticked possible duplicates
      and saves a new file  <name>_<date>_<time>_updated.xlsx  (the original is
      never changed) together with a review_decisions_<date>_<time>.xlsx audit trail
    - Save results writes  audit_results_<date>_<time>_*.xlsx

Run:  python DAT_v2_ui.py
'''
import os
import ast
import queue
import sys
import threading
import time
import contextlib
from concurrent.futures import CancelledError
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk, filedialog, messagebox
import matplotlib.pyplot as plt
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure
from dat_v2_process import (
    DuplicateAuditProcessor, timestamp_now, updated_history_filename, unique_path)

FILE_TYPES = (
    ('Excel or CSV files', '*.xlsx;*.xls;*.xlsb;*.csv'),
    ('Excel files', '*.xlsx;*.xls;*.xlsb'),
    ('CSV files', '*.csv'),
    ('All files', '*.*'))

# Strict mode keeps only the highest-confidence matches and shows every other candidate as
# New_entry. It starts OFF: on a 534-invoice labelled sample it found 62% of the duplicates,
# against 91.5% with it off. It can still be ticked under Settings > Strict mode.
STRICT_MODE_DEFAULT = False


class DuplicateAuditApp:
    '''Tkinter front-end for the v2 audit tool.'''
    VIEW_COL_NAME = 'View_History_Match'
    CHECK_COL_NAME = 'Add_To_History'
    CHECKED = '\u2611'      # ☑
    UNCHECKED = '\u2610'    # ☐
    TABS = [
        ('Exact duplicates', 'Exact_match'),
        ('Possible duplicates - please review', 'Potential_duplicate'),
        ('New records', 'New_entry')]
    # (dark colour, light colour) - still used to colour the summary graph bars
    COLORS = {
        'Exact_match': ('#C62828', '#FDECEA'),
        'Potential_duplicate': ('#E65100', '#FFF3E0'),
        'New_entry': ('#2E7D32', '#E8F5E9')}
    TIPS = {
        'Exact_match': 'These records are already in your history, so they will NOT be added.',
        'Potential_duplicate': (
            'Look at each row (double-click to compare it with the history record). '
            'Tick the box ONLY if you are sure it is NOT a duplicate - it will then be added to your history. '
            'Unticked rows are left out.'),
        'New_entry': 'Nothing similar was found in your history. These records are added automatically when you click "Update history".'}
    # Friendly wording for the progress bar, keyed by the progress value the engine reports.
    STAGES = [
        (0, 'Starting...'),
        (5, 'Reading your files...'),
        (25, 'Cleaning and standardising the data...'),
        (45, 'Preparing the comparison...'),
        (65, 'Looking for possible matches...'),
        (85, 'Working out which matches are real...'),
        (100, 'Finished.')]
    HEADINGS = {
        'Similarity_Score': 'Similarity',
        'Match_Reason': 'Why it was flagged',
        VIEW_COL_NAME: 'Compare with history',
        CHECK_COL_NAME: 'Add to history?'}

    def __init__(self, root):
        self.root = root
        self.root.title('Duplicate Audit Tool')
        self.root.geometry('1220x900')
        self.root.minsize(1000, 720)
        self._cancel_event = threading.Event()
        self._worker_thread = None
        self._ui_updates = queue.Queue()
        self.processor = DuplicateAuditProcessor(status_callback = self._on_status, progress_callback = self._on_progress, strict = STRICT_MODE_DEFAULT, cancel_event = self._cancel_event)
        self._treeview_row_map = { }
        self._review_items = { }          # result row id -> tree item id (possible-duplicates tab)
        self._review_checked = set()      # result row ids ticked "add to history"
        self._review_tv = None
        self._tab_frames = { }
        self._last_folder = None
        self._saved_update = None         # file name of the last history update made from the current results
        self._loading = { }               # 'history' / 'current' -> time the background load started
        self._file_widgets = { }          # 'history' / 'current' -> its entry, Browse button, status label and busy bar
        self._loading_ticker = False
        self._run_active = False
        self.setup_styles()
        self.create_menu()
        self.create_frames()
        self.setup_data_upload_frame()
        self.setup_column_selection_frame()
        self.setup_process_frame()
        self.setup_results_frame()
        self.setup_status_bar()
        self._refresh_columns_summary()
        self.root.after(50, self._drain_ui_updates)
        self.root.protocol('WM_DELETE_WINDOW', self.on_close)

    # ------------------------------------------------------------------ closing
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

    # ------------------------------------------------------------------ look & feel
    def setup_styles(self):
        style = ttk.Style(self.root)
        tkfont.nametofont('TkDefaultFont').configure(size = 10)
        tkfont.nametofont('TkTextFont').configure(size = 10)
        family = tkfont.nametofont('TkDefaultFont').actual('family')
        base = tkfont.nametofont('TkDefaultFont')
        self.font_bold = base.copy()
        self.font_bold.configure(weight = 'bold')
        self.font_large = base.copy()
        self.font_large.configure(size = 11)
        style.configure('Title.TLabel', font = (family, 20, 'bold'), foreground = '#1F3A5F')
        style.configure('Subtitle.TLabel', font = (family, 10), foreground = '#555555')
        style.configure('Hint.TLabel', foreground = '#555555')
        style.configure('Step.TLabelframe.Label', font = (family, 11, 'bold'), foreground = '#1F3A5F')
        style.configure('Primary.TButton', font = (family, 11, 'bold'), padding = (18, 8))
        style.configure('Secondary.TButton', padding = (12, 6))
        style.configure('Treeview', rowheight = 24)
        style.configure('Treeview.Heading', font = (family, 10, 'bold'))
        style.configure('TNotebook.Tab', padding = (14, 6))

    def create_menu(self):
        menubar = tk.Menu(self.root)
        settings_menu = tk.Menu(menubar, tearoff = False)
        self.strict_var = tk.BooleanVar(value = STRICT_MODE_DEFAULT)
        settings_menu.add_checkbutton(label = 'Strict mode (fewer false alarms)', variable = self.strict_var, command = lambda: self.processor.set_strict(self.strict_var.get()))
        settings_menu.add_separator()
        settings_menu.add_command(label = 'Preview Column Roles...', command = self.preview_column_roles)
        settings_menu.add_command(label = 'Reset History Cache (SQL)', command = self.reset_history_cache)
        menubar.add_cascade(label = 'Settings', menu = settings_menu)
        help_menu = tk.Menu(menubar, tearoff = False)
        help_menu.add_command(label = 'How to use this tool', command = self._show_help)
        help_menu.add_command(label = 'About', command = self._show_about)
        menubar.add_cascade(label = 'Help', menu = help_menu)
        self.root.config(menu = menubar)

    def _show_help(self):
        messagebox.showinfo('How to use this tool', (
            'Step 1  Choose your two files.\n'
            '           History = records you have already checked.\n'
            '           New records = the records you want to check now.\n\n'
            'Step 2  The tool chooses the columns to compare. You normally do not need to change them.\n\n'
            'Step 3  Click "Run the check" and wait for it to finish.\n\n'
            'Step 4  Open the "Possible duplicates" tab. Look at each row (double-click to compare).\n'
            '           Tick the box ONLY if the record is NOT a duplicate and should be added to your history.\n\n'
            'Then click "Save results" to keep a copy of the findings, and/or "Update history" to add the new records '
            '(and anything you ticked) to a NEW history file. Your original file is never changed.'))

    def _show_about(self):
        messagebox.showinfo('About', 'Duplicate Audit Tool v2\n\nFully offline duplicate-payment detection:\n  - SQL multi-pass blocking (persistent history cache)\n  - canonical + fuzzy invoice-number forensics\n  - audit test battery T1-T6 with explainable reasons\n\nNo cloud, no API keys, no embeddings.\n© 2026')

    def preview_column_roles(self):
        text = self.processor.preview_column_roles()
        win = tk.Toplevel(self.root)
        win.title('How your columns will be used')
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

    # ------------------------------------------------------------------ layout
    def create_frames(self):
        header = ttk.Frame(self.root)
        header.pack(fill = tk.X, padx = 16, pady = (12, 2))
        ttk.Label(header, text = 'Duplicate Audit Tool', style = 'Title.TLabel').pack(anchor = tk.W)
        ttk.Label(header, text = 'Compare your new records with your history, review anything that looks like a duplicate, then save.', style = 'Subtitle.TLabel').pack(anchor = tk.W)
        # The status bar is packed first so it is never squeezed out by the scrollable area.
        self.status_frame = ttk.Frame(self.root)
        self.status_frame.pack(fill = tk.X, side = tk.BOTTOM, padx = 16, pady = (2, 8))

        # Everything between the header and the status bar lives inside a vertical
        # scroll area, so the whole page (steps + graph + tables) can be scrolled
        # on small screens instead of the results being squeezed.
        scroll_host = ttk.Frame(self.root)
        scroll_host.pack(fill = tk.BOTH, expand = True)
        self._scroll_canvas = tk.Canvas(scroll_host, highlightthickness = 0, borderwidth = 0)
        vscroll = ttk.Scrollbar(scroll_host, orient = tk.VERTICAL, command = self._scroll_canvas.yview)
        self._scroll_canvas.configure(yscrollcommand = vscroll.set)
        vscroll.pack(side = tk.RIGHT, fill = tk.Y)
        self._scroll_canvas.pack(side = tk.LEFT, fill = tk.BOTH, expand = True)
        # The inner frame is the real parent for all the step frames.
        self.scroll_frame = ttk.Frame(self._scroll_canvas)
        self._scroll_window = self._scroll_canvas.create_window((0, 0), window = self.scroll_frame, anchor = 'nw')
        # Keep the scroll region in sync with the content, and make the inner frame
        # follow the canvas width so child frames fill the window horizontally.
        self.scroll_frame.bind('<Configure>', lambda e: self._scroll_canvas.configure(scrollregion = self._scroll_canvas.bbox('all')))
        self._scroll_canvas.bind('<Configure>', lambda e: self._scroll_canvas.itemconfigure(self._scroll_window, width = e.width))
        self._bind_mousewheel(self._scroll_canvas)

        parent = self.scroll_frame
        self.upload_frame = ttk.LabelFrame(parent, text = ' Step 1 \u00b7 Choose your two files ', style = 'Step.TLabelframe')
        self.upload_frame.pack(fill = tk.X, padx = 16, pady = 5)
        self.column_frame = ttk.LabelFrame(parent, text = ' Step 2 \u00b7 What will be compared ', style = 'Step.TLabelframe')
        self.column_frame.pack(fill = tk.X, padx = 16, pady = 5)
        self.process_frame = ttk.LabelFrame(parent, text = ' Step 3 \u00b7 Run the check ', style = 'Step.TLabelframe')
        self.process_frame.pack(fill = tk.X, padx = 16, pady = 5)
        self.results_frame = ttk.LabelFrame(parent, text = ' Step 4 \u00b7 Review the results and save ', style = 'Step.TLabelframe')
        self.results_frame.pack(fill = tk.X, padx = 16, pady = 5)

    # Inner widget classes that do their own vertical scrolling. When the pointer is
    # over one of these, the wheel must scroll IT, not the whole page.
    _SCROLLABLE_INNER = ('Treeview', 'Listbox', 'Text')

    def _bind_mousewheel(self, canvas):
        '''Scroll the page with the mouse wheel, but never while the pointer is over
        an inner scrollable widget (a results table or the column list) - those
        handle their own wheel so the big window no longer scrolls underneath them.'''
        def _wheel_delta(event):
            if event.num == 4:        # Linux wheel up
                return -1
            if event.num == 5:        # Linux wheel down
                return 1
            # Windows / macOS
            return int(-event.delta / 120) or (-1 if event.delta > 0 else 1)

        def _over_inner_scrollable(event):
            '''True if the widget under the pointer is (or sits inside) a widget that
            scrolls itself - and that widget can actually scroll in that direction.'''
            w = event.widget
            while w is not None and w is not canvas:
                try:
                    cls = w.winfo_class()
                except Exception:
                    cls = ''
                if cls in self._SCROLLABLE_INNER:
                    return w
                w = getattr(w, 'master', None)
            return None

        def _on_wheel(event):
            inner = _over_inner_scrollable(event)
            if inner is not None:
                # Let the inner widget scroll; only fall through to the page when the
                # inner widget is already at the end in the wheel's direction.
                delta = _wheel_delta(event)
                try:
                    first, last = inner.yview()
                except Exception:
                    first, last = (0.0, 1.0)
                at_top = first <= 0.0 and delta < 0
                at_bottom = last >= 1.0 and delta > 0
                if not (at_top or at_bottom):
                    inner.yview_scroll(delta, 'units')
                    return 'break'
                # Inner widget can't scroll further: stop here so the page does not
                # start scrolling out from under a table the user is reading.
                return 'break'
            canvas.yview_scroll(_wheel_delta(event), 'units')
            return 'break'

        # Bind on <Enter>/<Leave> so the wheel is only intercepted while the pointer is
        # inside the scrollable page area.
        canvas.bind('<Enter>', lambda _e: (
            canvas.bind_all('<MouseWheel>', _on_wheel),
            canvas.bind_all('<Button-4>', _on_wheel),
            canvas.bind_all('<Button-5>', _on_wheel)))
        canvas.bind('<Leave>', lambda _e: (
            canvas.unbind_all('<MouseWheel>'),
            canvas.unbind_all('<Button-4>'),
            canvas.unbind_all('<Button-5>')))

    def _file_row(self, kind, row, caption, hint, path_var, browse_cmd, load_cmd):
        '''One "choose a file" row. Returns the label that shows the load status.'''
        text = ttk.Frame(self.upload_frame)
        text.grid(row = row, column = 0, padx = (10, 6), pady = 6, sticky = 'w')
        ttk.Label(text, text = caption, font = self.font_bold).pack(anchor = tk.W)
        ttk.Label(text, text = hint, style = 'Hint.TLabel').pack(anchor = tk.W)
        entry = ttk.Entry(self.upload_frame, textvariable = path_var)
        entry.grid(row = row, column = 1, padx = 6, pady = 6, sticky = 'we')
        entry.bind('<Return>', lambda _e: load_cmd())
        browse = ttk.Button(self.upload_frame, text = 'Browse...', style = 'Secondary.TButton', command = browse_cmd)
        browse.grid(row = row, column = 2, padx = 6, pady = 6)
        # Status cell: the text, plus a moving bar that is only shown while the file loads.
        cell = ttk.Frame(self.upload_frame)
        cell.grid(row = row, column = 3, padx = (6, 10), pady = 6, sticky = 'w')
        status = ttk.Label(cell, text = 'Not loaded yet', foreground = '#777777', width = 30)
        status.grid(row = 0, column = 0, sticky = 'w')
        bar = ttk.Progressbar(cell, mode = 'indeterminate', length = 200)
        bar.grid(row = 1, column = 0, sticky = 'we')
        bar.grid_remove()
        self._file_widgets[kind] = { 'entry': entry, 'browse': browse, 'status': status, 'bar': bar }
        return status

    def setup_data_upload_frame(self):
        self.upload_frame.columnconfigure(1, weight = 1)
        self.history_path_var = tk.StringVar()
        self.current_path_var = tk.StringVar()
        self.history_status_label = self._file_row('history', 0, 'History file', 'Records you have already checked', self.history_path_var, self.browse_history_file, self.load_history_data)
        self.current_status_label = self._file_row('current', 1, 'New records file', 'The records you want to check now', self.current_path_var, self.browse_current_file, self.load_current_data)

    def setup_column_selection_frame(self):
        self.columns_summary_var = tk.StringVar()
        top = ttk.Frame(self.column_frame)
        top.pack(fill = tk.X, padx = 10, pady = 8)
        self.change_columns_btn = ttk.Button(top, text = 'Change columns...', style = 'Secondary.TButton', command = self._toggle_column_picker)
        self.change_columns_btn.pack(side = tk.RIGHT)
        ttk.Button(top, text = 'See how columns are used', style = 'Secondary.TButton', command = self.preview_column_roles).pack(side = tk.RIGHT, padx = 8)
        ttk.Label(top, textvariable = self.columns_summary_var, wraplength = 820, justify = tk.LEFT).pack(side = tk.LEFT, fill = tk.X, expand = True)
        # Hidden until "Change columns..." is clicked.
        self.column_picker = ttk.Frame(self.column_frame)
        self._column_picker_visible = False
        ttk.Label(self.column_picker, text = 'Tick the columns to compare (Ctrl+click for several):', style = 'Hint.TLabel').pack(anchor = tk.W, padx = 10)
        lb_frame = ttk.Frame(self.column_picker)
        lb_frame.pack(fill = tk.X, padx = 10, pady = 4)
        ysb = ttk.Scrollbar(lb_frame, orient = tk.VERTICAL)
        xsb = ttk.Scrollbar(lb_frame, orient = tk.HORIZONTAL)
        self.column_listbox = tk.Listbox(lb_frame, selectmode = tk.MULTIPLE, exportselection = False, yscrollcommand = ysb.set, xscrollcommand = xsb.set, height = 6, width = 40)
        ysb.config(command = self.column_listbox.yview)
        xsb.config(command = self.column_listbox.xview)
        ysb.pack(side = tk.RIGHT, fill = tk.Y)
        xsb.pack(side = tk.BOTTOM, fill = tk.X)
        self.column_listbox.pack(side = tk.LEFT, fill = tk.BOTH, expand = True)
        self.column_listbox.bind('<<ListboxSelect>>', lambda _e: self._apply_column_selection())
        btn_frame = ttk.Frame(self.column_picker)
        btn_frame.pack(fill = tk.X, padx = 10, pady = (0, 8))
        ttk.Button(btn_frame, text = 'Select all', command = self.select_all_columns).pack(side = tk.LEFT, padx = (0, 4))
        ttk.Button(btn_frame, text = 'Clear', command = self.deselect_all_columns).pack(side = tk.LEFT, padx = 4)
        # Explicit confirm so the user is never left wondering whether the tick took.
        ttk.Button(btn_frame, text = 'Save selection', style = 'Primary.TButton', command = self.save_column_selection).pack(side = tk.RIGHT)

    def setup_process_frame(self):
        row = ttk.Frame(self.process_frame)
        row.pack(fill = tk.X, padx = 10, pady = 8)
        self.run_button = ttk.Button(row, text = 'Run the check', style = 'Primary.TButton', command = self.process_data)
        self.run_button.pack(side = tk.LEFT)
        self.stage_var = tk.StringVar(value = 'Choose your two files above, then click "Run the check".')
        ttk.Label(row, textvariable = self.stage_var, font = self.font_large, width = 42).pack(side = tk.LEFT, padx = 14)
        self.progress_var = tk.DoubleVar()
        self.progress_bar = ttk.Progressbar(row, variable = self.progress_var, maximum = 100)
        self.progress_bar.pack(side = tk.LEFT, fill = tk.X, expand = True)

    def setup_results_frame(self):
        # Action row at the top of Step 4 (buttons stay visible without scrolling into them).
        action = ttk.Frame(self.results_frame)
        action.pack(fill = tk.X, side = tk.TOP, padx = 8, pady = (6, 8))
        self.update_history_button = ttk.Button(action, text = 'Update history...', style = 'Primary.TButton', command = self.update_history)
        self.update_history_button.pack(side = tk.RIGHT, padx = (8, 0))
        self.save_results_button = ttk.Button(action, text = 'Save results...', style = 'Secondary.TButton', command = self.save_results)
        self.save_results_button.pack(side = tk.RIGHT)
        self.action_hint_var = tk.StringVar(value = 'After you have reviewed the results: "Save results" keeps a copy of the findings; "Update history" adds the new records (and anything you ticked) to a NEW history file.')
        ttk.Label(action, textvariable = self.action_hint_var, style = 'Hint.TLabel', wraplength = 760, justify = tk.LEFT).pack(side = tk.LEFT)

        # Summary graph + the three result tables stay in a tabbed notebook, exactly
        # as before. It sits inside the scrollable page and is given a natural height
        # so the whole window (steps + this area) can be scrolled.
        self._tab_frames = { }
        self.results_notebook = ttk.Notebook(self.results_frame, height = 360)
        self.results_notebook.pack(fill = tk.X, expand = False, padx = 4)
        self.summary_tab = ttk.Frame(self.results_notebook)
        self.results_notebook.add(self.summary_tab, text = 'Summary')
        self.fig = Figure(figsize = (5, 3))
        self.ax = self.fig.add_subplot(111)
        self.canvas = FigureCanvasTkAgg(self.fig, master = self.summary_tab)
        self.canvas.get_tk_widget().pack(fill = tk.BOTH, expand = True)
        self._draw_summary_placeholder()
        for label, match_type in self.TABS:
            tab = ttk.Frame(self.results_notebook)
            self.results_notebook.add(tab, text = label)
            self._tab_frames[match_type] = tab
            self.setup_treeview(tab, match_type)

    def setup_treeview(self, parent, match_type):
        outer = ttk.Frame(parent)
        outer.pack(fill = tk.BOTH, expand = True)
        top = ttk.Frame(outer)
        top.pack(fill = tk.X, padx = 6, pady = (6, 2))
        ttk.Label(top, text = self.TIPS[match_type], style = 'Hint.TLabel', wraplength = 1000, justify = tk.LEFT).pack(anchor = tk.W)
        frame = ttk.Frame(outer)
        vsb = ttk.Scrollbar(frame, orient = 'vertical')
        hsb = ttk.Scrollbar(frame, orient = 'horizontal')
        tv = ttk.Treeview(frame, show = 'headings', yscrollcommand = vsb.set, xscrollcommand = hsb.set)
        vsb.config(command = tv.yview)
        hsb.config(command = tv.xview)
        tv.bind('<Double-1>', self._on_treeview_double_click)
        tv.bind('<Return>', self._on_treeview_return)
        if match_type != 'New_entry':
            bar = ttk.Frame(outer)
            bar.pack(fill = tk.X, side = tk.BOTTOM, padx = 6, pady = 4)
            if match_type == 'Potential_duplicate':
                self._review_tv = tv
                self.review_count_var = tk.StringVar(value = '0 of 0 ticked')
                ttk.Button(bar, text = 'Tick all', command = lambda: self.tick_all(True)).pack(side = tk.LEFT)
                ttk.Button(bar, text = 'Untick all', command = lambda: self.tick_all(False)).pack(side = tk.LEFT, padx = 6)
                ttk.Label(bar, textvariable = self.review_count_var, font = self.font_bold).pack(side = tk.LEFT, padx = 12)
                tv.bind('<Button-1>', self._on_review_click)
                tv.bind('<space>', self._on_review_space)
            ttk.Button(bar, text = 'Compare with history', style = 'Secondary.TButton', command = (lambda t = tv: self._show_history_for_selection(t))).pack(side = tk.RIGHT)
        frame.pack(fill = tk.BOTH, expand = True, padx = 6, pady = 2)
        vsb.pack(side = tk.RIGHT, fill = tk.Y)
        hsb.pack(side = tk.BOTTOM, fill = tk.X)
        tv.pack(fill = tk.BOTH, expand = True)
        setattr(self, f'''{match_type}_treeview''', tv)

    def setup_status_bar(self):
        self.status_var = tk.StringVar(value = 'Ready. Everything runs on this computer - nothing is sent over the network.')
        ttk.Label(self.status_frame, textvariable = self.status_var, style = 'Hint.TLabel', anchor = tk.W).pack(fill = tk.X)

    # ------------------------------------------------------------------ status / progress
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
            self._schedule_ui_update(lambda v = value: self._apply_progress(v))
        except Exception:
            pass

    def _apply_progress(self, value: float):
        self.progress_var.set(value)
        text = self.STAGES[0][1]
        for threshold, label in self.STAGES:
            if value >= threshold:
                text = label
        self.stage_var.set(text)

    def update_status(self, message: str):
        self._on_status(message)

    @contextlib.contextmanager
    def _busy(self, message):
        '''Show the wait cursor and a message while something slow runs on the main thread.'''
        self.root.config(cursor = 'watch')
        self.status_var.set(message)
        self.root.update_idletasks()
        try:
            yield
        finally:
            self.root.config(cursor = '')

    # ------------------------------------------------------------------ step 1: files
    def browse_history_file(self):
        filename = filedialog.askopenfilename(title = 'Choose your HISTORY file (records already checked)', filetypes = FILE_TYPES)
        if filename:
            self.history_path_var.set(filename)
            self.load_history_data()

    def browse_current_file(self):
        filename = filedialog.askopenfilename(title = 'Choose the NEW RECORDS file (records to check now)', filetypes = FILE_TYPES)
        if filename:
            self.current_path_var.set(filename)
            self.load_current_data()

    @staticmethod
    def _clean_path(value):
        # People paste paths copied from Explorer, which come wrapped in quotes.
        return value.strip().strip('"').strip()

    def _set_file_status(self, label, text, ok):
        # ok: True = loaded (green), False = problem (red), None = in progress (blue)
        label.config(text = text, foreground = { True: '#2E7D32', False: '#C62828', None: '#1565C0' }[ok])

    def load_history_data(self):
        self._start_load('history')

    def load_current_data(self):
        self._start_load('current')

    LOAD_TEXT = {
        'history': ('History file', 'your history file', 'Please choose your history file first (click "Browse...").'),
        'current': ('New records file', 'your new records file', 'Please choose the file with the new records first (click "Browse...").')}

    def _start_load(self, kind):
        '''Read a file in the background so the window stays responsive.'''
        title, what, missing = self.LOAD_TEXT[kind]
        path = self._clean_path((self.history_path_var if kind == 'history' else self.current_path_var).get())
        if kind in self._loading:
            return None
        if not path:
            messagebox.showerror(f'{title} missing', missing)
            return None
        widgets = self._file_widgets[kind]
        if not os.path.isfile(path):
            self._set_file_status(widgets['status'], 'File not found', False)
            messagebox.showerror(f'{title} not found', f'The file could not be found:\n{path}\n\nPlease check the name or click "Browse..." to choose it again.')
            return None
        self._loading[kind] = time.monotonic()
        self._set_file_status(widgets['status'], 'Loading... 0 s', None)
        widgets['bar'].grid()
        widgets['bar'].start(12)
        widgets['entry'].state(['disabled'])
        widgets['browse'].state(['disabled'])
        self.update_status(f'Loading {what} ({os.path.basename(path)})...')
        self._refresh_run_button()
        self._start_loading_ticker()
        threading.Thread(target = self._load_thread, args = (kind, path), daemon = True).start()

    def _load_thread(self, kind, path):
        # Runs off the main thread: reads the file only. Everything on screen is
        # updated afterwards by _finish_load on the main thread.
        error = None
        try:
            if kind == 'history':
                self.processor.load_history_data(path)
            else:
                self.processor.load_current_data(path)
        except Exception as exc:
            error = exc
        self._schedule_ui_update(lambda: self._finish_load(kind, path, error))

    def _start_loading_ticker(self):
        if not self._loading_ticker:
            self._loading_ticker = True
            self.root.after(500, self._tick_loading)

    def _tick_loading(self):
        # Shows how long each file has been loading, so a big file does not look frozen.
        if self._cancel_event.is_set() or not self._loading:
            self._loading_ticker = False
            return None
        for kind, started in self._loading.items():
            self._file_widgets[kind]['status'].config(text = f'''Loading... {int(time.monotonic() - started)} s''')
        self.root.after(500, self._tick_loading)

    def _finish_load(self, kind, path, error):
        self._loading.pop(kind, None)
        widgets = self._file_widgets[kind]
        widgets['bar'].stop()
        widgets['bar'].grid_remove()
        widgets['entry'].state(['!disabled'])
        widgets['browse'].state(['!disabled'])
        if error is None:
            frame = self.processor.history_df if kind == 'history' else self.processor.current_df
            (self.history_path_var if kind == 'history' else self.current_path_var).set(path)
            self._set_file_status(widgets['status'], f'''\u2714 Loaded: {len(frame):,} records''', True)
            self.update_column_selection()
        else:
            title, what, _missing = self.LOAD_TEXT[kind]
            self._set_file_status(widgets['status'], 'Could not open this file', False)
            self.update_status(f'''Error loading {what}: {error}''')
            messagebox.showerror(f'Could not open {what}', f'''The file could not be opened. Please check it is a normal Excel or CSV file that is not open in another program.\n\nDetails: {error}''')
        self._refresh_run_button()

    def _refresh_run_button(self):
        '''"Run the check" is available only when no file is loading and no check is running.'''
        busy = bool(self._loading) or self._run_active
        self.run_button.state(['disabled' if busy else '!disabled'])

    # ------------------------------------------------------------------ step 2: columns
    def update_column_selection(self):
        self.column_listbox.delete(0, tk.END)
        if not self.processor.both_files_loaded():
            self._refresh_columns_summary()
            return None
        columns = self.processor.get_available_columns()
        if not columns:
            self.processor.set_key_columns([])
            self._refresh_columns_summary()
            self.update_status('No columns are shared between the two files.')
            return None
        for col in columns:
            self.column_listbox.insert(tk.END, col)
        # Keep a previous choice (minus columns that no longer exist in both files);
        # otherwise start with every shared column selected.
        kept = [c for c in self.processor.key_columns if c in columns]
        self.processor.set_key_columns(kept)
        if kept:
            for i, col in enumerate(columns):
                if col in kept:
                    self.column_listbox.select_set(i)
        else:
            self.column_listbox.select_set(0, tk.END)
        self._apply_column_selection()
        self.update_status(f'''{len(columns)} column(s) shared by both files.''')

    def _refresh_columns_summary(self):
        if not self.processor.both_files_loaded():
            self.columns_summary_var.set('Load both files above and the tool will choose the columns to compare for you.')
            return None
        if not self.processor.get_available_columns():
            self.columns_summary_var.set('The two files have no column names in common, so they cannot be compared. Please check you picked the right files.')
            return None
        cols = self.processor.key_columns
        if not cols:
            self.columns_summary_var.set('No columns are selected. Click "Change columns..." and tick at least one.')
            return None
        shown = ', '.join(cols[:12]) + (f''' ... and {len(cols) - 12} more''' if len(cols) > 12 else '')
        self.columns_summary_var.set(f'''The tool will compare these {len(cols)} columns (they exist in both files): {shown}''')

    def _toggle_column_picker(self):
        if self._column_picker_visible:
            self.column_picker.pack_forget()
            self.change_columns_btn.config(text = 'Change columns...')
        else:
            self.column_picker.pack(fill = tk.X)
            self.change_columns_btn.config(text = 'Hide column list')
        self._column_picker_visible = not self._column_picker_visible

    def _apply_column_selection(self, warn = False):
        '''Use the ticked columns in the list. Returns True when at least one is selected.'''
        available = set(self.processor.get_available_columns())
        selected = [self.column_listbox.get(i) for i in self.column_listbox.curselection()]
        selected = [c for c in selected if c in available]
        self.processor.set_key_columns(selected)
        self._refresh_columns_summary()
        if not selected:
            if warn:
                messagebox.showwarning('Warning', 'No columns selected. Load both files, then select columns that exist in both.')
            return False
        self.update_status(f'''Selected {len(selected)} key columns for matching''')
        return True

    def select_all_columns(self):
        if not self.processor.both_files_loaded():
            return None
        self.column_listbox.select_set(0, tk.END)
        self._apply_column_selection()

    def deselect_all_columns(self):
        self.column_listbox.selection_clear(0, tk.END)
        self._apply_column_selection()

    def save_column_selection(self):
        '''Confirm and lock in the current column selection, with clear feedback.'''
        if not self._apply_column_selection(warn = True):
            return None
        cols = self.processor.key_columns
        # Collapse the picker so the summary line shows the saved state.
        if self._column_picker_visible:
            self._toggle_column_picker()
        shown = ', '.join(cols[:12]) + (f''' ... and {len(cols) - 12} more''' if len(cols) > 12 else '')
        messagebox.showinfo('Columns saved', f'''Saved {len(cols)} column(s) to compare:\n\n{shown}''')
        self.update_status(f'''Saved {len(cols)} column(s) for matching.''')

    # ------------------------------------------------------------------ step 3: run
    def process_data(self):
        if self._cancel_event.is_set() or self._run_active or (self._worker_thread is not None and self._worker_thread.is_alive()):
            return
        if self._loading:
            messagebox.showinfo('Please wait', 'Your files are still loading. When both show "Loaded", click "Run the check".')
            return None
        if self.processor.history_df is None:
            messagebox.showerror('Step 1 is not finished', 'Please choose and load your HISTORY file first.')
            return None
        if self.processor.current_df is None:
            messagebox.showerror('Step 1 is not finished', 'Please choose and load the NEW RECORDS file first.')
            return None
        if not self.processor.key_columns:
            messagebox.showerror('Step 2 is not finished', 'No columns are selected. Click "Change columns..." and tick at least one.')
            return None
        self._run_active = True
        self._refresh_run_button()
        self.progress_var.set(0)
        self.stage_var.set(self.STAGES[0][1])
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
            self._schedule_ui_update(lambda e = exc: self._on_run_failed(e))

    def _on_run_failed(self, exc):
        self._run_active = False
        self._refresh_run_button()
        self.stage_var.set('The check could not be completed.')
        messagebox.showerror('The check could not be completed', f'''Something went wrong while checking your data.\n\nDetails: {exc}''')

    # ------------------------------------------------------------------ step 4: results
    def _draw_summary_placeholder(self):
        self.ax.clear()
        self.ax.axis('off')
        self.ax.text(0.5, 0.5, 'Your results will appear here\nafter you run the check.', ha = 'center', va = 'center', fontsize = 13, color = '#777777', transform = self.ax.transAxes)
        self.canvas.draw()

    def update_results_display(self):
        try:
            self._fill_results()
        finally:
            self._run_active = False
            self._refresh_run_button()

    def _fill_results(self):
        result_df = self.processor.result_df
        if result_df is None:
            return None
        self._treeview_row_map.clear()
        self._review_items.clear()
        self._review_checked.clear()
        self._saved_update = None
        front = [
            'Similarity_Score',
            'Match_Reason']
        base_cols = [c for c in result_df.columns if c not in front + [
            'Match_Status',
            self.VIEW_COL_NAME,
            'Top_K_Indices',
            'Top_K_Scores',
            'Matching_History_Index']]
        counts = self.processor.get_match_counts()
        for (label, match_type), count in zip(self.TABS, counts):
            tv = getattr(self, f'''{match_type}_treeview''')
            for item in tv.get_children():
                tv.delete(item)
            display_columns = [self.VIEW_COL_NAME] + front + base_cols
            if match_type == 'Potential_duplicate':
                display_columns = [self.CHECK_COL_NAME] + display_columns
            if match_type == 'New_entry':
                display_columns = [c for c in display_columns if c != self.VIEW_COL_NAME]
            tv['columns'] = display_columns
            for col in display_columns:
                heading = self.HEADINGS.get(col, col)
                if col == self.CHECK_COL_NAME:
                    tv.column(col, width = 110, anchor = tk.CENTER, stretch = False)
                elif col == self.VIEW_COL_NAME:
                    tv.column(col, width = 165, anchor = tk.W, stretch = False)
                elif col == 'Match_Reason':
                    tv.column(col, width = 340, anchor = tk.W)
                elif col == 'Similarity_Score':
                    tv.column(col, width = 90, anchor = tk.W, stretch = False)
                else:
                    tv.column(col, width = 120, anchor = tk.W)
                tv.heading(col, text = heading)
            tv.tag_configure('has_match', background = '#EAF6FF')
            tv.tag_configure('suspect', background = '#FFF3E0')
            tv.tag_configure('ticked', background = '#DDF1DC')
            tv.tag_configure('no_match', background = '#FFFFFF')
            filtered = self.processor.get_results_by_status(match_type)
            row_map = { }
            for result_idx, row in filtered.iterrows():
                indices = self._parse_history_indices(row.get('Matching_History_Index'))
                if indices:
                    short = indices if len(indices) <= 3 else indices[:3] + ['...']
                    view_text = f'''\u25b6 View {short}'''
                    tag = 'suspect' if match_type == 'Potential_duplicate' else 'has_match'
                else:
                    (view_text, tag) = ('', 'no_match')
                values = []
                for col in display_columns:
                    if col == self.CHECK_COL_NAME:
                        values.append(self.UNCHECKED)
                        continue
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
                if match_type == 'Potential_duplicate':
                    self._review_items[int(result_idx)] = item_id
            self._treeview_row_map[id(tv)] = row_map
            self.results_notebook.tab(self._tab_frames[match_type], text = f'''{label} ({count:,})''')
        self._refresh_review_counter()
        self.update_summary_visualization()
        (exact, potential, new) = counts
        self.stage_var.set('Finished.')
        self.update_status(f'''Done. {new:,} new record(s), {potential:,} possible duplicate(s) to review, {exact:,} exact duplicate(s).''')
        # Take the reviewer straight to what needs a decision.
        if potential:
            self.results_notebook.select(self._tab_frames['Potential_duplicate'])
        else:
            self.results_notebook.select(self.summary_tab)

    def update_summary_visualization(self):
        if self.processor.result_df is None:
            return None
        (exact, potential, new) = self.processor.get_match_counts()
        self.ax.clear()
        self.ax.set_axis_on()
        categories = [
            'Exact\nduplicates',
            'Possible\nduplicates',
            'New\nrecords']
        counts = [
            exact,
            potential,
            new]
        colors = [self.COLORS[s][0] for s in ('Exact_match', 'Potential_duplicate', 'New_entry')]
        self.ax.bar(categories, counts, color = colors)
        top = max(counts) or 1
        for i, c in enumerate(counts):
            self.ax.text(i, c + top * 0.02, f'''{c:,}''', ha = 'center', fontweight = 'bold')
        self.ax.set_title(f'''Results at a glance - {sum(counts):,} records checked''')
        self.ax.set_ylabel('Number of records')
        self.ax.spines['top'].set_visible(False)
        self.ax.spines['right'].set_visible(False)
        try:
            self.fig.tight_layout()
        except Exception:
            pass
        self.canvas.draw()

    # ---- tick boxes for possible duplicates
    def _ticked_indices(self):
        '''Ticked result rows that really are possible duplicates.'''
        return sorted(self._review_checked & set(self.processor.potential_duplicate_indices()))

    def _refresh_review_counter(self):
        total = len(self._review_items)
        ticked = len(self._review_checked & set(self._review_items))
        self.review_count_var.set(f'''{ticked} of {total} ticked - these will be added to your history''')

    def _set_review_checked(self, result_idx, checked):
        if checked:
            self._review_checked.add(result_idx)
        else:
            self._review_checked.discard(result_idx)
        item = self._review_items.get(result_idx)
        if item is not None:
            tv = self._review_tv
            tv.set(item, self.CHECK_COL_NAME, self.CHECKED if checked else self.UNCHECKED)
            tv.item(item, tags = ('ticked' if checked else 'suspect',))
        self._refresh_review_counter()

    def _toggle_review_item(self, item):
        result_idx = self._treeview_row_map.get(id(self._review_tv), { }).get(item)
        if result_idx is not None:
            self._set_review_checked(result_idx, result_idx not in self._review_checked)

    def _on_review_click(self, event):
        tv = event.widget
        if tv.identify_region(event.x, event.y) != 'cell' or tv.identify_column(event.x) != '#1':
            return None
        item = tv.identify_row(event.y)
        if item:
            self._toggle_review_item(item)

    def _on_review_space(self, event):
        for item in event.widget.selection():
            self._toggle_review_item(item)
        return 'break'

    def tick_all(self, checked = True):
        for result_idx in list(self._review_items):
            self._set_review_checked(result_idx, checked)

    # ---- compare with history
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
        tv = event.widget
        if tv.identify_region(event.x, event.y) != 'cell':
            return None
        # Tk delivers a fast second click as <Double-1> INSTEAD of <Button-1>, so a
        # quick tick-then-untick must be handled here too: every click on the tick
        # box toggles it, and it never opens the popup.
        if tv is self._review_tv and tv.identify_column(event.x) == '#1':
            item = tv.identify_row(event.y)
            if item:
                self._toggle_review_item(item)
            return None
        self._show_history_for_selection(tv)

    def _on_treeview_return(self, event):
        self._show_history_for_selection(event.widget)

    def _show_history_for_selection(self, treeview):
        selection = treeview.selection()
        if not selection:
            messagebox.showinfo('No row selected', 'Please click a row first.')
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
            messagebox.showinfo('No history match', 'This row is a NEW record - there is no matching history record to display.')
            return None
        self._open_history_detail_window(result_row, all_indices, result_idx)

    def _open_history_detail_window(self, current_row, history_indices, result_idx = None):
        win = tk.Toplevel(self.root)
        win.title('Compare - new record vs history')
        win.geometry('1150x680')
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
        left = ttk.LabelFrame(paned, text = 'New record')
        paned.add(left, weight = 1)
        self._render_record_table(left, self._row_to_display_dict(current_row))
        right = ttk.LabelFrame(paned, text = 'Matched history record(s)')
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
        if result_idx is not None and status == 'Potential_duplicate':
            # Let the reviewer decide right here, while looking at both records.
            var = tk.BooleanVar(value = result_idx in self._review_checked)
            ttk.Checkbutton(win, text = 'This is NOT a duplicate - add it to my history', variable = var, command = lambda: self._set_review_checked(result_idx, var.get())).pack(pady = (4, 0))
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

    # ------------------------------------------------------------------ save / update
    def _pick_folder(self, title):
        '''Ask for a folder; remembers the last one. Returns None if cancelled.'''
        start = self._last_folder
        if not start and self.processor.history_path:
            start = os.path.dirname(self.processor.history_path)
        options = { 'title': title, 'mustexist': True }
        if start and os.path.isdir(start):
            options['initialdir'] = start
        folder = filedialog.askdirectory(**options)
        if folder:
            self._last_folder = folder
        return folder or None

    def save_results(self):
        if self.processor.result_df is None:
            messagebox.showerror('Nothing to save yet', 'Please run the check first (Step 3).')
            return None

        try:
            save_dir = self._pick_folder('Choose the folder to save the results in')
            if not save_dir:
                return None
            base_name = f'''audit_results_{timestamp_now()}'''
            with self._busy('Saving the results...'):
                written = self.processor.save_results(save_dir, base_name = base_name)
            self.update_status(f'''Results saved to {save_dir}''')
            names = '\n'.join('   ' + os.path.basename(p) for p in written)
            messagebox.showinfo('Results saved', f'''Saved {len(written)} files in:\n{save_dir}\n\n{names}''')
        except Exception as exc:
            self.update_status(f'''Error saving results: {exc}''')
            messagebox.showerror('Could not save the results', f'''The results could not be saved. Please check the folder is writable and the files are not open in Excel.\n\nDetails: {exc}''')

    def update_history(self):
        p = self.processor
        if p.result_df is None or p.history_df is None:
            messagebox.showerror('Nothing to update yet', 'Please run the check first (Step 3).')
            return None

        try:
            new_count = len(p.get_results_by_status('New_entry'))
            ticked = self._ticked_indices()
            potential_count = len(p.potential_duplicate_indices())
            if new_count + len(ticked) == 0:
                messagebox.showinfo('Nothing to add', 'There are no new records and no possible duplicates ticked, so there is nothing to add to the history.')
                return None
            left_out = potential_count - len(ticked)
            summary = f'''This will add to your history:\n   {new_count:,} new record(s)\n   {len(ticked):,} possible duplicate(s) you ticked as "not a duplicate"\n'''
            if left_out:
                summary += f'''\nLeft out: {left_out:,} possible duplicate(s) you did not tick.\n'''
            if self._saved_update:
                summary += f'''\nNote: you already saved an updated history from these results ({self._saved_update}).\n'''
            summary += '\nA NEW file is created - your original history file is not changed.\n\nContinue?'
            if not messagebox.askyesno('Update the history?', summary):
                return None
            folder = self._pick_folder('Choose the folder to save the updated history in')
            if not folder:
                return None
            stamp = timestamp_now()
            with self._busy('Saving the updated history - this can take a moment for large files...'):
                updated = p.build_updated_history(include_potential = ticked)
                path = unique_path(os.path.join(folder, updated_history_filename(p.history_path, stamp)))
                p.write_dataframe(updated, path)
            self._saved_update = os.path.basename(path)
            log_note = ''
            if potential_count:
                try:
                    log = p.build_review_log(ticked)
                    log_path = unique_path(os.path.join(folder, f'''review_decisions_{stamp}.xlsx'''))
                    p.write_dataframe(log, log_path)
                    log_note = f'''\n\nYour decisions were recorded in:\n{log_path}'''
                except Exception as exc:
                    log_note = f'''\n\n(The decisions file could not be saved: {exc})'''
            self.update_status(f'''History updated: {new_count:,} new + {len(ticked):,} reviewed record(s) added. Saved to {path}''')
            messagebox.showinfo('History updated', f'''Added {new_count:,} new record(s) and {len(ticked):,} reviewed possible duplicate(s).\n\nSaved as:\n{path}\n\nYour original history file was not changed.{log_note}''')
            p.clear_cache()
            if messagebox.askyesno('Use the updated history?', 'Do you want to use the updated file as your history for the next check?'):
                self.history_path_var.set(path)
                self.load_history_data()
                return None
        except Exception as exc:
            self.update_status(f'''Error updating history: {exc}''')
            messagebox.showerror('Could not update the history', f'''The history could not be updated. Please check the folder is writable and the files are not open in Excel.\n\nDetails: {exc}''')


if __name__ == '__main__':
    root = tk.Tk()
    app = DuplicateAuditApp(root)
    root.mainloop()
