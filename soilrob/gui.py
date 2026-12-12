"""SoilRob Thermal Workbench • local desktop entry point."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from collections import Counter

import numpy as np
from PySide6 import QtCore as C, QtGui as G, QtWidgets as W
from . import batch, reader, science, validation
from .render import colorize
from .storage import input_files, generated
from .gui_common import Job, button, row, combo, label, details, table, fill, page, section, displaynum, scientific, compact
from .gui_view import NativeView, pixmap, Histogram, Scale
from .gui_controls import ControlPages


VIEWS = ("Camera display", "Visible RGB", "Raw signal", "Temperature", "Profile difference",
         "Embedded preview", "Swapped count candidate")
STYLE = """
QMainWindow, QWidget { font-family: 'Segoe UI','DejaVu Sans'; font-size: 10pt; color: #23332f; }
QWidget#shell { background: #f3f5f2; }
QFrame#mast { background: #193b36; }
QLabel#brand { color: #f4faf6; font-size: 16pt; font-weight: 600; }
QLabel#headline { color: #253e35; font-size: 14pt; font-weight: 600; }
QLabel#section { margin-top: 6px; color: #284e43; font-size: 10pt; font-weight: 650; }
QLabel#metric { color: #205548; font-size: 23pt; font-weight: 650; }
QLabel#context { padding: 6px; color: #dcebe5; background: #294d44; }
QPushButton, QComboBox, QLineEdit, QDoubleSpinBox { padding: 4px; }
QPushButton#primary { background: #32695b; border: 0; border-radius: 3px; color: white; padding: 7px 12px; }
QTabBar::tab { padding: 5px 7px; }
QTabBar::tab:selected { border-bottom: 2px solid #33705d; }
QListWidget, QTableWidget, QPlainTextEdit { background: #fafcf9; }
QToolTip { color: black; background: #fffbdc; }
"""


class Workbench(ControlPages, W.QMainWindow):
    def __init__(self):
        super().__init__()
        if "Segoe UI" not in G.QFontDatabase.families():
            from matplotlib import get_data_path
            G.QFontDatabase.addApplicationFont(str(Path(get_data_path())/"fonts/ttf/DejaVuSans.ttf"))
            G.QFontDatabase.addApplicationFont(str(Path(get_data_path())/"fonts/ttf/DejaVuSans-Bold.ttf"))
            W.QApplication.setFont(G.QFont("DejaVu Sans",10))
        self.setWindowTitle("SoilRob Thermal Workbench")
        self.setMinimumSize(900,600)
        self.resize(1500,880)
        self.prefs = C.QSettings("SoilRob","Thermal Workbench")
        self.pool = C.QThreadPool(self)
        self.pool.setMaxThreadCount(2)
        self.job = None
        self.load_job = None
        self.want = None
        self.inventory = {}
        self.roots = set()
        self.frame = None
        self.grid = self.recorded_grid = self.active_profile = None
        self.specs, self.user_regions, self.companions = {}, {}, {}
        self.raw_references = {}
        self.geometry_evidence = {}
        self.independent_checks = {}
        self.ref_path, self.refs = "", None
        self.output_dir = str(self.prefs.value("output", ""))
        self.tool_path = str(self.prefs.value("exiftool", ""))
        self.last_run = None
        self.shared_limits = None
        self.shared_hashes = []
        self.shared_profiles = []
        self.evidence = "Unassessed"
        self.check_row = {}
        self._building = True
        self._layout()
        self._building = False
        self.apply_preset()
        self.refresh()
        self.setStyleSheet(STYLE)
        geometry = self.prefs.value("geometry")
        if isinstance(geometry,C.QByteArray):
            self.restoreGeometry(geometry)

    def _layout(self):
        shell = W.QWidget()
        shell.setObjectName("shell")
        self.setCentralWidget(shell)
        base = W.QVBoxLayout(shell)
        base.setContentsMargins(0,0,0,0)
        base.setSpacing(0)
        mast = W.QFrame()
        mast.setObjectName("mast")
        top = W.QHBoxLayout(mast)
        top.setContentsMargins(14,8,14,8)
        brand=label("SoilRob  /  Thermal Workbench","brand")
        brand.setWordWrap(False)
        top.addWidget(brand)
        top.addStretch()
        for txt, fn in (("Add files…",self.add_files),("Add folder…",self.add_folder),
                       ("Check against FLIR",lambda:self.tabs.setCurrentIndex(3)),
                       ("Export batch",lambda:self.tabs.setCurrentIndex(4))):
            b = button(txt,fn)
            top.addWidget(b)
        base.addWidget(mast)
        self.context = label("", "context")
        base.addWidget(self.context)
        splitter = W.QSplitter(C.Qt.Horizontal)
        base.addWidget(splitter,1)
        left = W.QWidget()
        l = W.QVBoxLayout(left)
        section(l,"File queue")
        self.filter_text = W.QLineEdit()
        self.filter_text.setPlaceholderText("Find filename or folder")
        self.filter_text.setAccessibleName("Search file queue")
        self.filter_text.textChanged.connect(self.filter_items)
        l.addWidget(self.filter_text)
        self.filter_box = combo(["All files","Missing raw grid","Missing RGB","Conversion blocked","Failed display","Duplicate content"])
        self.filter_box.currentIndexChanged.connect(self.filter_items)
        l.addWidget(self.filter_box)
        self.queue = W.QListWidget()
        self.queue.setAccessibleName("Input file queue")
        self.queue.setSelectionMode(W.QAbstractItemView.ExtendedSelection)
        self.queue.setIconSize(C.QSize(54,41))
        self.queue.currentItemChanged.connect(self.choose_item)
        self.queue.itemSelectionChanged.connect(self.update_scope)
        l.addWidget(self.queue,1)
        self.summary = label("No files")
        l.addWidget(self.summary)
        self.recursive = W.QCheckBox("Include subfolders")
        l.addWidget(self.recursive)
        l.addWidget(button("Retry selected",self.retry_selected))
        splitter.addWidget(left)
        central = W.QWidget()
        c = W.QVBoxLayout(central)
        self.filename = label("Select an image", "headline")
        c.addWidget(self.filename)
        self.view_mode = combo(VIEWS)
        self.view_mode.setAccessibleName("Primary view")
        self.view_mode.currentIndexChanged.connect(self.draw)
        self.side = W.QCheckBox("Side by side")
        self.side.toggled.connect(self.toggle_side)
        self.side_mode = combo(VIEWS)
        self.side_mode.setAccessibleName("Secondary independent view")
        self.side_mode.setCurrentText("Raw signal")
        self.side_mode.currentIndexChanged.connect(self.draw)
        self.side_mode.hide()
        c.addWidget(row(self.view_mode,self.side,self.side_mode))
        self.images = W.QSplitter(C.Qt.Horizontal)
        self.viewer, self.viewer2 = NativeView(), NativeView()
        self.images.addWidget(self.viewer)
        self.images.addWidget(self.viewer2)
        self.viewer2.hide()
        for view in (self.viewer,self.viewer2):
            view.hovered.connect(lambda p,v=view:self.cursor(v,p))
            view.region_created.connect(self.add_region)
        c.addWidget(self.images,1)
        self.scale_bar = Scale()
        c.addWidget(self.scale_bar)
        self.legend = label()
        c.addWidget(self.legend)
        self.legend2 = label()
        c.addWidget(self.legend2)
        self.legend2.hide()
        self.grid_lines = W.QCheckBox("Pixel grid")
        self.grid_lines.toggled.connect(self.draw)
        c.addWidget(row(button("Fit",self.fit_views),button("−",lambda:self.zoom_views(.8)),
                        button("+",lambda:self.zoom_views(1.25)),self.grid_lines))
        self.cursor_label = label("Move the pointer over an image for native pixel coordinates.")
        c.addWidget(self.cursor_label)
        splitter.addWidget(central)
        self.tabs = W.QTabWidget()
        self.tabs.setAccessibleName("Workflow controls")
        self.build_inspect()
        self.build_profile()
        self.build_measure()
        self.build_check()
        self.build_export()
        splitter.addWidget(self.tabs)
        splitter.setSizes([225,745,435])
        splitter.setStretchFactor(1,1)
        self.progress = W.QProgressBar()
        self.progress.setFixedWidth(130)
        self.progress.setRange(0,1)
        self.progress.setValue(0)
        self.progress.setAccessibleName("Work progress")
        self.cancel_button = button("Cancel", self.cancel)
        self.cancel_button.setEnabled(False)
        self.statusBar().addPermanentWidget(self.progress)
        self.statusBar().addPermanentWidget(self.cancel_button)
        file_menu = self.menuBar().addMenu("&File")
        for text, shortcut, fn in (("Add files…","Ctrl+O",self.add_files),("Add folder…","Ctrl+Shift+O",self.add_folder),
                                   ("Clear queue","",self.clear_queue),("Diagnostics…","",self.diagnostics),
                                   ("Quit","Ctrl+Q",self.close)):
            a = file_menu.addAction(text)
            if shortcut:
                a.setShortcut(G.QKeySequence(shortcut))
            a.triggered.connect(fn)
        for key, n in (("Alt+Down",1),("Alt+Up",-1)):
            a = G.QShortcut(G.QKeySequence(key),self)
            a.activated.connect(lambda n=n:self.queue.setCurrentRow(max(0,min(self.queue.count()-1,self.queue.currentRow()+n))))

    def build_inspect(self):
        layout = page(self.tabs,"Inspect")
        section(layout,"Whole-frame median")
        self.median = label("—","metric")
        layout.addWidget(self.median)
        self.hist = Histogram()
        layout.addWidget(self.hist)
        self.hist_text = label()
        layout.addWidget(self.hist_text)
        self.capabilities = table(["Property","Observed value"])
        self.capabilities.setMinimumHeight(190)
        layout.addWidget(self.capabilities)
        layout.addWidget(button("Metadata and calibration…",self.metadata_dialog))
        layout.addWidget(button("Map or verify visible image…",self.map_companion))
        section(layout,"Display settings")
        form = W.QFormLayout()
        layout.addLayout(form)
        self.palette = combo(["inferno","magma","viridis","gray"])
        self.reverse = W.QCheckBox("Reverse")
        form.addRow("&Palette",row(self.palette,self.reverse))
        self.scale_mode = combo(["Per image","Percentiles","Manual","Shared batch"])
        self.lo, self.hi = W.QDoubleSpinBox(), W.QDoubleSpinBox()
        for spin in (self.lo,self.hi):
            spin.setDecimals(3)
            spin.setRange(-1e7,1e7)
        self.lo.setValue(2)
        self.hi.setValue(98)
        form.addRow("&Limits",self.scale_mode)
        form.addRow("Lower / upper",row(self.lo,self.hi))
        self.shared_btn = button("Calculate shared limits",self.shared_scale)
        self.shared_btn.setToolTip("Use the extrema across all finite pixels of the currently active profile in each queued image.")
        form.addRow("",self.shared_btn)
        self.marks = W.QCheckBox("Min / max markers")
        self.labels = W.QCheckBox("Region labels")
        self.labels.setChecked(True)
        self.isotherm = W.QCheckBox("Contour (°C)")
        self.threshold = W.QDoubleSpinBox()
        self.threshold.setRange(-273.14,5000)
        self.threshold.setValue(25)
        form.addRow(row(self.marks,self.labels))
        form.addRow(row(self.isotherm,self.threshold))
        for w in (self.palette,self.scale_mode):
            w.currentIndexChanged.connect(self.draw)
        for w in (self.reverse,self.marks,self.labels,self.isotherm):
            w.toggled.connect(self.draw)
        for w in (self.lo,self.hi,self.threshold):
            w.valueChanged.connect(self.draw)
        layout.addStretch()

    def notice(self, text):
        self.statusBar().showMessage(str(text),12000)

    def error(self, text):
        W.QMessageBox.warning(self, "SoilRob Thermal Workbench", str(text))

    def guard_output(self, target):
        p = Path(target).resolve()
        protected = {Path(q).resolve() for q in self.inventory}
        protected.update(Path(q).resolve() for q in self.companions.values())
        protected.update(Path(q).resolve() for q in self.raw_references.values())
        protected.update(Path(q).resolve() for q in self.geometry_evidence.values())
        protected.update(Path(v["replay"]["path"]).resolve() for v in self.independent_checks.values()
                         if v.get("replay",{}).get("path"))
        protected.update(Path(q).resolve() for q in (self.ref_path,self.mapping_path) if q)
        if generated(p) or any(p.is_relative_to(q.parent) for q in protected) or any(p.is_relative_to(r) for r in self.roots):
            raise ValueError("Choose a results location outside the selected source folders.")

    def do(self, fn, finished, on_item=None):
        if self.job:
            self.notice("A task is running. Cancel it or wait for completion.")
            return
        job = Job(fn)
        self.job = job
        job.signals.progress.connect(self.progress_changed)
        if on_item:
            job.signals.item.connect(on_item)
        def end(value):
            if self.job is job:
                self.job = None
                self.cancel_button.setEnabled(False)
                self.progress.setRange(0,1)
                self.progress.setValue(0 if job.stop.is_set() else 1)
                finished(value)
        def fail(msg):
            end(None)
            self.error(msg)
        job.signals.finished.connect(end)
        job.signals.failed.connect(fail)
        self.progress.setRange(0,0)
        self.cancel_button.setEnabled(True)
        self.pool.start(job)

    def progress_changed(self, done,total,message):
        self.progress.setRange(0,max(total,1))
        self.progress.setValue(done)
        self.statusBar().showMessage(message)

    def cancel(self):
        if self.job:
            self.job.stop.set()
            self.notice("Cancelling after the current file…")

    def add_files(self):
        names,_ = W.QFileDialog.getOpenFileNames(self,"Select original camera files",str(self.prefs.value("input","")),
                                                  "JPEG images (*.jpg *.jpeg *.JPG *.JPEG)")
        if names:
            self.prefs.setValue("input",str(Path(names[0]).parent))
            self.scan(names)

    def add_folder(self):
        name = W.QFileDialog.getExistingDirectory(self,"Select original JPEG folder",str(self.prefs.value("input","")))
        if name:
            self.prefs.setValue("input",name)
            self.scan([name])

    def retry_selected(self):
        paths = self.selected_paths()
        if paths:
            self.scan(paths, retry=True)

    def scan(self, paths, retry=False):
        if self.job:
            self.notice("Wait for the current task before adding files.")
            return
        recursive = self.recursive.isChecked()
        roots = {Path(p).resolve() for p in paths if Path(p).is_dir()}
        self.roots.update(roots)
        prior = set() if retry else set(self.inventory)
        raw_files = {p:self.raw_references.get(r["sha"]) for p,r in self.inventory.items()}
        geometries = {p:self.geometry_evidence.get(r["sha"]) for p,r in self.inventory.items()}
        exe, companions = self.tool_path or None, self.companions.copy()
        def work(sig, stop):
            found = []
            seen = set(prior)
            selected,_=input_files(paths,recursive)
            for src,_ in selected:
                if stop.is_set():
                    return 0
                if src not in seen:
                    seen.add(src)
                    found.append(src)
            n = 0
            for src in sorted(found):
                if stop.is_set():
                    break
                sig.progress.emit(n,len(found),f"Inspecting {src.name}")
                try:
                    extra={"camera_geometry":geometries[src]} if geometries.get(src) else {}
                    frame = reader.read_image(src,exe,companions.get(str(src)),raw_files.get(src),**extra)
                    record = compact(frame)
                except Exception as exc:
                    record = dict(path=src,sha="",thumb=None,statuses={},warnings=[str(exc)],model="",times={},
                                  tools=0,orientation="",shape=None,temp=False,display_size=None,embedded_bytes=0,
                                  raw_bytes=0,visible_size=None,counts=False,reason=str(exc),size=0)
                sig.item.emit(record)
                n+=1
            return n
        def ended(n):
            self.filter_items()
            self.refresh_export()
            self.notice(f"Inspected {n or 0} files · {len(self.inventory)} in queue")
            if self.queue.currentItem() is None and self.queue.count():
                self.queue.setCurrentRow(0)
            elif retry:
                self.choose_item(self.queue.currentItem())
        self.do(work,ended,self.receive_item)

    def receive_item(self, record):
        path = record["path"]
        old = self.inventory.get(path)
        item = old["item"] if old else W.QListWidgetItem(path.name,self.queue)
        record["item"] = item
        self.inventory[path] = record
        item.setData(C.Qt.UserRole,str(path))
        item.setToolTip(str(path)+"\n"+"\n".join(record["warnings"]))
        if record["thumb"] is not None:
            item.setIcon(G.QIcon(pixmap(record["thumb"])))
        self.shared_limits = None

    def filter_items(self,*_):
        if not hasattr(self,"queue"):
            return
        counts = Counter(r["sha"] for r in self.inventory.values() if r["sha"])
        q = self.filter_text.text().casefold()
        for path,r in self.inventory.items():
            tests = [True, not r["counts"],not r["visible_size"],not r["temp"],not r["display_size"],counts[r["sha"]]>1]
            r["item"].setHidden(q not in str(path).casefold() or not tests[self.filter_box.currentIndex()])
        self.summary.setText(f"Files: {len(self.inventory)}  ·  Raw grids: {sum(r['counts'] for r in self.inventory.values())}\n"
                             f"Temperature grids ready: {sum(r['temp'] for r in self.inventory.values())}")

    def selected_paths(self):
        return [Path(i.data(C.Qt.UserRole)) for i in self.queue.selectedItems() if i.data(C.Qt.UserRole)]

    def choose_item(self, current, previous=None):
        self.want = Path(current.data(C.Qt.UserRole)) if current and current.data(C.Qt.UserRole) else None
        self.frame = None
        self.refresh()
        self._load_next()

    def _load_next(self):
        if self.load_job or not self.want:
            return
        p = self.want
        exe, companion = self.tool_path or None, self.companions.get(str(p))
        raw = self.raw_references.get(self.inventory.get(p,{}).get("sha"))
        geom=self.geometry_evidence.get(self.inventory.get(p,{}).get("sha"))
        extra={"camera_geometry":geom} if geom else {}
        job = Job(lambda sig, stop: reader.read_image(p,exe,companion,raw,**extra))
        self.load_job = job
        def received(frame):
            self.load_job = None
            if self.want == p:
                self.frame = frame
                self.refresh()
            else:
                self._load_next()
        def failed(message):
            received(None)
            self.notice(message)
        job.signals.finished.connect(received)
        job.signals.failed.connect(failed)
        self.pool.start(job)

    def clear_queue(self):
        if self.job:
            return self.notice("Cancel the task before clearing the queue.")
        self.want = None
        self.inventory.clear()
        self.roots.clear()
        self.specs.clear()
        self.profiles_by_hash.clear()
        self.user_regions.clear()
        self.companions.clear()
        self.raw_references.clear()
        self.geometry_evidence.clear()
        self.independent_checks.clear()
        self.shared_limits = None
        self.queue.clear()
        self.frame = None
        self.filter_items()
        self.refresh()
        self.refresh_export()

    def refresh(self):
        if self._building:
            return
        f = self.frame
        self.grid = self.recorded_grid = self.active_profile = None
        self.calc_reason = ""
        if f is not None:
            try:
                self.active_profile,self.recorded_grid,_,self.calc_reason = scientific(f)
                self.grid = self.recorded_grid
                if f.sha256 in self.specs:
                    self.active_profile,self.grid,_,self.calc_reason = scientific(f,self.specs[f.sha256])
            except (ValueError,TypeError) as exc:
                self.calc_reason = str(exc)
        self.frame_stats = science.stats(self.grid) if self.grid is not None else {}
        self.median.setText(displaynum(self.frame_stats.get("median_c"))+" °C")
        vals = self.grid[np.isfinite(self.grid)] if self.grid is not None else np.array([])
        self.hist.bins = np.histogram(vals,bins=32)[0] if vals.size else []
        self.hist.update()
        self.hist_text.setText(f"{vals.size:,} valid pixels  ·  {displaynum(vals.min())} to {displaynum(vals.max())} °C" if vals.size else "Temperature distribution unavailable")
        self.filename.setText(("Synthetic  ·  " if f.metadata.get("synthetic") else "")+f.path.name if f else self.want.name if self.want else "Select an image")
        caprows=[]
        if f:
            caprows = [("Camera",f.model),("Source SHA-256",f.sha256),("Sensor orientation",f.orientation),
                       ("Raw dimensions",str(f.counts.shape[::-1]) if f.counts is not None else (str(f.candidate_counts.shape[::-1])+" candidate" if f.candidate_counts is not None else "—")),
                       ("Saved tools",len(f.tools)),("Occurrences",sum(r["sha"]==f.sha256 for r in self.inventory.values())),
                       *f.statuses.items(),*f.times.items(),("Calculation",self.calc_reason or "Available"),("Warnings","\n".join(f.warnings))]
        fill(self.capabilities,caprows)
        self.refresh_profile()
        self.refresh_measures()
        self.refresh_check()
        self.draw()

    def render_settings(self):
        mode = ["auto","percentile","manual","manual"][self.scale_mode.currentIndex()]
        lo,hi = self.lo.value(),self.hi.value()
        if self.scale_mode.currentIndex()==3:
            if self.shared_limits is None:
                raise ValueError("Calculate shared limits for the current queue and profiles.")
            lo,hi = self.shared_limits
        if mode=="manual" and lo>=hi:
            raise ValueError("The upper display limit must exceed the lower limit.")
        if mode=="percentile" and not 0<=lo<hi<=100:
            raise ValueError("Percentiles must satisfy 0 ≤ lower < upper ≤ 100.")
        result=dict(palette=self.palette.currentText(),reverse=self.reverse.isChecked(),mode=mode,
                    vmin=lo,vmax=hi,low=self.lo.value(),high=self.hi.value())
        if self.scale_mode.currentIndex()==3:
            result["shared_hashes"]=self.shared_hashes
            result["shared_profile_selection"]=self.shared_profiles
        return result

    def shared_scale(self):
        paths = list(self.inventory)
        exe,companions,specs = self.tool_path or None,self.companions.copy(),self.specs.copy()
        raw = {p:self.raw_references.get(r["sha"]) for p,r in self.inventory.items()}
        def work(sig,stop):
            extrema,hashes,profiles=[],[],[]
            for i,path in enumerate(paths):
                if stop.is_set():
                    return None
                sig.progress.emit(i,len(paths),f"Reading display limits · {path.name}")
                f=reader.read_image(path,exe,companions.get(str(path)),raw.get(path))
                prof,grid,_,_=scientific(f,specs.get(f.sha256))
                if grid is not None and np.isfinite(grid).any():
                    extrema.append((float(np.nanmin(grid)),float(np.nanmax(grid))))
                    hashes.append(f.sha256)
                    profiles.append({"source_sha256":f.sha256,"profile_hash":prof["profile_hash"],"name":prof["name"]})
            if not extrema:
                raise ValueError("No valid temperature pixels in this queue.")
            lo,hi=min(x for x,y in extrema),max(y for x,y in extrema)
            return (lo,hi if hi>lo else np.nextafter(lo,np.inf)),hashes,profiles
        def done(value):
            if value:
                self.shared_limits,self.shared_hashes,self.shared_profiles=value
                self.scale_mode.setCurrentIndex(3)
                self.draw()
                self.notice(f"Shared limits use the active profile in {len(self.shared_profiles)} of {len(paths)} queued images.")
        self.do(work,done)

    def draw(self,*_):
        if self._building:
            return
        f = self.frame
        self.scale_bar.colors = None
        self.legend.clear()
        self.legend2.clear()
        self.shared_btn.setEnabled(bool(self.inventory))
        self.lo.setEnabled(self.scale_mode.currentIndex() in (1,2))
        self.hi.setEnabled(self.lo.isEnabled())
        for view,choice in ((self.viewer,self.view_mode),(self.viewer2,self.side_mode)):
            if view is self.viewer2 and not self.side.isChecked():
                continue
            mode=choice.currentText()
            native=mode in ("Temperature","Profile difference","Raw signal","Swapped count candidate")
            view.show_grid=self.grid_lines.isChecked()
            view.labels=self.labels.isChecked()
            view.regions=self.overlay_regions() if f and native else []
            view.extrema,view.contours=[],[]
            image=None
            msg="Choose a JPEG file or folder to inspect."
            if f:
                if mode=="Camera display":
                    image=f.display
                    msg="Camera display unavailable. Inspect file warnings or choose another JPEG."
                elif mode=="Visible RGB":
                    image=f.visible
                    msg=f"{f.statuses.get('rgb','RGB_UNCONFIRMED')}\nMap a verified visible companion in Inspect."
                elif mode=="Embedded preview":
                    image=f.embedded_preview
                    msg="No decodable embedded preview. Inspect metadata and payload availability."
                else:
                    arr=None
                    if mode=="Raw signal":
                        arr=f.counts if f.counts is not None else f.candidate_counts
                        units="Digital counts"+(" · byte order unresolved" if f.counts is None else "")
                        msg=f"{f.statuses.get('raw','NO_THERMAL_PAYLOAD')}\nInspect the payload and decoder diagnostics."
                    elif mode=="Swapped count candidate":
                        arr=f.candidate_counts.byteswap() if f.candidate_counts is not None and f.counts is None else None
                        units="Digital counts · byte-swapped candidate"
                        msg="This alternative is available for an unresolved 16-bit payload."
                    elif mode=="Temperature":
                        arr=self.grid
                        units="°C"
                        msg=(self.calc_reason+"\n" if self.calc_reason else "")+(
                            "Inspect the raw plane and recorded calibration. Use Check to supply matching independent evidence.")
                    else:
                        units="°C difference"
                        if self.grid is not None and self.recorded_grid is not None and f.sha256 in self.specs:
                            arr=science.compare_profiles(self.recorded_grid,self.grid)["difference"]
                        msg="Apply an alternative physical profile to compare with As recorded."
                    if arr is not None:
                        try:
                            settings=self.render_settings() if mode=="Temperature" else {"palette":self.palette.currentText(),"reverse":self.reverse.isChecked(),"mode":"auto"}
                            image,(lo,hi),under,over=colorize(arr,settings)
                            if view is self.viewer:
                                ramp=dict(settings,mode="manual",vmin=lo,vmax=hi)
                                if hi>lo:
                                    strip=colorize(np.linspace(lo,hi,256).reshape(1,-1),ramp)[0]
                                    self.scale_bar.colors=pixmap(strip)
                            legend=self.legend if view is self.viewer else self.legend2
                            legend.setText(f"{mode} · {displaynum(lo)} – {displaynum(hi)} {units}   ·   clipped ↓ {under}  ↑ {over}   ·   invalid {np.size(arr)-np.isfinite(arr).sum()}")
                            if self.marks.isChecked() and np.isfinite(arr).any():
                                for index,tag in [(np.nanargmin(arr),"min"),(np.nanargmax(arr),"max")]:
                                    y,x=np.unravel_index(index,arr.shape)
                                    view.extrema.append((int(x),int(y),tag))
                            if self.isotherm.isChecked() and mode=="Temperature" and min(arr.shape)>1:
                                import contourpy
                                view.contours=contourpy.contour_generator(z=np.ma.masked_invalid(arr)).lines(self.threshold.value())
                        except (ValueError,TypeError) as exc:
                            msg=str(exc)
            view.put(image,native,msg if image is None else "")
        self.scale_bar.update()
        name=self.specs.get(f.sha256,{}).get("name","As recorded") if f else "As recorded"
        unit={"Raw signal":"Digital counts","Swapped count candidate":"Digital counts","Temperature":"°C","Profile difference":"Δ °C"}.get(self.view_mode.currentText(),"image pixels")
        self.context.setText(f"{self.filename.text()}    ·    {name}    ·    {unit}    ·    {self.evidence}")

    def cursor(self,view,point):
        if not point:
            self.cursor_label.setText("Pointer outside the image.")
            return
        x,y=point
        msg=f"x {x}   y {y}"
        if view.native and self.frame:
            if self.frame.counts is not None:
                msg+=f"   ·   {self.frame.counts[y,x]} digital counts"
            if self.grid is not None:
                msg+=f"   ·   {displaynum(self.grid[y,x])} °C"
        else:
            msg+="   ·   independent image coordinates"
        self.cursor_label.setText(msg)

    def toggle_side(self,enabled):
        self.viewer2.setVisible(enabled)
        self.side_mode.setVisible(enabled)
        self.legend2.setVisible(enabled)
        self.draw()

    def fit_views(self):
        for v in (self.viewer,self.viewer2):
            v.fit()

    def zoom_views(self,factor):
        for v in (self.viewer,self.viewer2):
            if v.underMouse() or v is self.viewer:
                v.zoom(factor)

    def metadata_dialog(self):
        if not self.frame:
            return
        dia=W.QDialog(self)
        dia.setWindowTitle("Metadata and calibration")
        dia.resize(740,620)
        layout=W.QVBoxLayout(dia)
        out=details()
        f=self.frame
        out.setPlainText(json.dumps(dict(metadata=f.metadata,exif=f.exif,calibration=f.calibration,settings=f.settings,times=f.times,tools=f.tools),ensure_ascii=False,indent=2,default=str))
        layout.addWidget(out)
        dia.exec()

    def diagnostics(self):
        dia=W.QDialog(self)
        dia.setWindowTitle("Decoder diagnostics")
        layout=W.QVBoxLayout(dia)
        result=details()
        result.setPlainText(json.dumps(reader.diagnostics(self.tool_path or None),indent=2,default=str))
        layout.addWidget(result)
        def select():
            name,_=W.QFileDialog.getOpenFileName(dia,"Choose ExifTool executable","","ExifTool (*.exe)")
            if name:
                self.tool_path=name
                self.prefs.setValue("exiftool",name)
                result.setPlainText(json.dumps(reader.diagnostics(name),indent=2,default=str))
                self.notice("Retry selected files to inspect with the new decoder.")
        layout.addWidget(button("Choose ExifTool…",select))
        layout.addWidget(label("The bundled local reader handles supported FLIR records. ExifTool adds grouped metadata and binary extraction."))
        dia.resize(540,320)
        dia.exec()

    def map_companion(self):
        if not self.frame:
            return
        name,_=W.QFileDialog.getOpenFileName(self,"Select a known visible photograph or reviewed embedded-image declaration","",
                                            "Photograph or declaration (*.jpg *.jpeg *.png *.tif *.tiff *.json)")
        if name:
            self.companions[str(self.frame.path)]=str(Path(name).resolve())
            self.scan([self.frame.path],retry=True)

    def closeEvent(self,event):
        if self.job or self.load_job:
            self.cancel()
            self.notice("Please close again when the active file operation finishes.")
            event.ignore()
        else:
            self.prefs.setValue("geometry",self.saveGeometry())
            event.accept()


def main(argv=None):
    args=sys.argv[1:] if argv is None else list(argv)
    app=W.QApplication.instance() or W.QApplication(["SoilRob Thermal Workbench"])
    window=Workbench()
    window.show()
    if args:
        window.scan(args)
    return app.exec()


if __name__=="__main__":
    raise SystemExit(main())

