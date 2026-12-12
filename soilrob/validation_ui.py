"""Local native-grid and spot/box comparison dialog."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from PySide6 import QtCore as C, QtWidgets as W

from . import validation as v
from .storage import digest


def _combo(items):
    field = W.QComboBox()
    field.addItems(items)
    return field


def _spin(maximum, value=0, minimum=0):
    field = W.QSpinBox()
    field.setRange(minimum,maximum)
    field.setValue(value)
    return field


class CheckDialog(W.QDialog):
    def __init__(self,parent,grid,source_sha256,profile_hash,method_version):
        super().__init__(parent)
        self.setWindowTitle("Independent reference comparison")
        self.resize(790,780)
        self.grid = None if grid is None else np.asarray(grid,dtype=float)
        self.source_sha = source_sha256
        self.profile_sha = profile_hash
        self.method = method_version
        from .reader import READER_VERSION
        self.reader_version = READER_VERSION
        self.reviewed = None
        self.completed = None
        self.report_folder = None
        outer = W.QVBoxLayout(self)
        scroll = W.QScrollArea()
        scroll.setWidgetResizable(True)
        inner = W.QWidget()
        layout = W.QVBoxLayout(inner)
        scroll.setWidget(inner)
        outer.addWidget(scroll)
        identity = W.QPlainTextEdit(f"Source SHA-256   {source_sha256}\nProfile SHA-256   {profile_hash}\nMethod   {method_version}")
        identity.setReadOnly(True)
        identity.setMaximumHeight(74)
        layout.addWidget(identity)
        form = W.QFormLayout()
        layout.addLayout(form)
        self.mode = _combo(["Native grid","Spot and box worksheet"])
        form.addRow("&Reference",self.mode)
        file_row = W.QHBoxLayout()
        self.path = W.QLineEdit()
        file_row.addWidget(self.path)
        pick = W.QPushButton("Browse…")
        file_row.addWidget(pick)
        form.addRow("Reference &CSV",file_row)
        self.tabs = W.QStackedWidget()
        layout.addWidget(self.tabs)
        grid_panel = W.QWidget()
        self.tabs.addWidget(grid_panel)
        grid_form = W.QFormLayout(grid_panel)
        self.delimiter = _combo(["Comma","Semicolon"])
        self.decimal = _combo(["Point","Comma"])
        self.units = _combo(["C","K","F"])
        self.headers = _spin(1000)
        self.columns = _spin(1000)
        self.missing = W.QLineEdit("NA,NaN")
        for label,field in [("Field separator",self.delimiter),("Decimal separator",self.decimal),
                            ("Reference unit",self.units),("Skip header rows",self.headers),
                            ("Skip label columns",self.columns),("Additional missing tokens (comma separated)",self.missing)]:
            grid_form.addRow(label,field)
        h,w = self.grid.shape if self.grid is not None else (1,1)
        self.extent = _combo(["Full native frame","Explicit region"])
        grid_form.addRow("Reference extent",self.extent)
        bounds = W.QHBoxLayout()
        self.bounds = [_spin(w),_spin(h),_spin(w,w),_spin(h,h)]
        for key,spin in zip(("x0","y0","x1","y1"),self.bounds):
            spin.setAccessibleName(key)
            bounds.addWidget(W.QLabel(key))
            bounds.addWidget(spin)
            spin.setEnabled(False)
        grid_form.addRow("Native bounds [start, end)",bounds)
        self.extent.currentIndexChanged.connect(lambda idx: [s.setEnabled(bool(idx)) for s in self.bounds])
        self.software = W.QLineEdit()
        self.version = W.QLineEdit()
        self.settings = W.QLineEdit()
        self.ref_sha = W.QLineEdit()
        for label,field in [("Reference software",self.software),("Reference software version",self.version),
                            ("Reference profile / physical settings",self.settings),("Reference image SHA-256",self.ref_sha)]:
            grid_form.addRow(label,field)
        self.confirm = W.QCheckBox("I verified the source, effective settings and native orientation (top left, x right, y down).")
        grid_form.addRow(self.confirm)
        worksheet_panel = W.QWidget()
        self.tabs.addWidget(worksheet_panel)
        ws = W.QVBoxLayout(worksheet_panel)
        guide = W.QLabel("In the reference program, verify identical physical settings and native coordinates. "
            "Record an asymmetric set across several images, including a central point, near-corner pixels, a steep gradient and a box. "
            "Use one row per single-pixel spot or half-open rectangle. Record averaging explicitly. "
            "The worksheet matches the source and profile digests above. See docs/worksheet.md for the field guide.")
        guide.setWordWrap(True)
        ws.addWidget(guide)
        template = W.QPushButton("Save blank worksheet…")
        ws.addWidget(template)
        tolform = W.QFormLayout()
        layout.addLayout(tolform)
        self.tol = W.QLineEdit()
        self.tol.setPlaceholderText("Leave blank for descriptive differences")
        self.justification = W.QLineEdit()
        tolform.addRow("Tolerance (°C)",self.tol)
        tolform.addRow("Tolerance justification",self.justification)
        self.preview = W.QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setMinimumHeight(155)
        layout.addWidget(self.preview)
        buttons = W.QHBoxLayout()
        outer.addLayout(buttons)
        for label, callback in [("Preview reference",self.preview_file),("Compare",self.compare),("Save report…",self.save_report)]:
            button=W.QPushButton(label)
            buttons.addWidget(button)
            button.clicked.connect(lambda _,fn=callback:self.run_ui(fn))
        done = W.QPushButton("Close")
        buttons.addWidget(done)
        done.clicked.connect(self.accept)
        self.mode.currentIndexChanged.connect(self.tabs.setCurrentIndex)
        pick.clicked.connect(self.pick_file)
        template.clicked.connect(lambda:self.run_ui(self.save_template))
        if self.grid is None:
            self.preview.setPlainText("The selected profile has no calculated grid. You can prepare a spot/box worksheet.")

    def run_ui(self, callback):
        try:
            callback()
        except (ValueError,OSError,TypeError,KeyError,IndexError) as err:
            W.QMessageBox.warning(self,"Comparison",str(err))

    def pick_file(self):
        name, _ = W.QFileDialog.getOpenFileName(self,"Select independent reference","","CSV (*.csv);;All files (*)")
        if name:
            self.path.setText(name)

    def input_options(self):
        return {"delimiter":"," if self.delimiter.currentIndex()==0 else ";",
                "decimal":"." if self.decimal.currentIndex()==0 else ",", "unit":self.units.currentText(),
                "skip_rows":self.headers.value(),"skip_columns":self.columns.value(),
                "missing_values":[""]+[s.strip() for s in self.missing.text().split(",") if s.strip()]}

    def _context(self):
        path=Path(self.path.text())
        if not path.is_file():
            raise ValueError("Select the independent CSV first")
        return {"source_sha256":self.source_sha,"profile_hash":self.profile_sha,"method_version":self.method,
                "reader_version":self.reader_version, "computed_grid_sha256":v.grid_digest(self.grid) if self.grid is not None else None,
                "reference_filename":path.name,"reference_sha256":digest(path),"mode":self.mode.currentText(),
                "options":self.input_options(),"extent":[s.value() for s in self.bounds] if self.extent.currentIndex() else None}

    def preview_file(self):
        ctx=self._context()
        path=Path(self.path.text())
        if self.mode.currentIndex()==0:
            src=v.read_grid(path,**ctx["options"])
            y,x=src.shape
            x0,y0,*_ = ctx["extent"] or (0,0)
            with path.open(encoding="utf-8-sig",newline="") as file:
                header=[file.readline()[:160].rstrip() for _ in range(min(ctx["options"]["skip_rows"],4))]
            summary=(f"Imported {y} rows × {x} columns in source unit {self.units.currentText()}. "
                     f"Missing cells: {int((~np.isfinite(src)).sum())}.\n"
                     f"Native orientation assumed. Origin (x, y) = ({x0}, {y0}).\n"
                     f"Skipped header sample: {header}\nTop-left sample (°C)\n"
                     + np.array2string(src[:4,:6],precision=3))
        else:
            import csv
            with path.open(encoding="utf-8-sig",newline="") as f:
                reader=csv.DictReader(f)
                if set(v.WORKSHEET_COLUMNS)-set(reader.fieldnames or []):
                    raise ValueError("Use the SoilRob worksheet column headers")
                examples=[]
                n=0
                for n,row in enumerate(reader,1):
                    if n<=4:
                        examples.append(f"{row['reference_type']} ({row['x0']},{row['y0']}) {row['statistic']} = {row['value']} {row['unit']}")
                summary=f"Worksheet rows: {n}\n"+"\n".join(examples)
        if digest(path)!=ctx["reference_sha256"]:
            raise ValueError("Reference changed during preview")
        self.preview.setPlainText(summary)
        self.reviewed=ctx
        self.completed=None

    def _all_settings(self,ctx):
        ctx.update(tolerance_c=float(self.tol.text()) if self.tol.text().strip() else None,
                   justification=self.justification.text(), software=self.software.text().strip(),
                   software_version=self.version.text().strip(), settings=self.settings.text().strip(),
                   source_sha256_in_reference=self.ref_sha.text().strip().lower(),
                   equivalent_settings_and_native_orientation_confirmed=self.confirm.isChecked())
        return ctx

    def compare(self):
        self.completed=None
        self.report_folder=None
        ctx=self._context()
        if ctx!=self.reviewed:
            raise ValueError("Preview the current reference and extent before comparing")
        if self.grid is None:
            raise ValueError("A calculated temperature grid is required")
        self._all_settings(ctx)
        path=Path(self.path.text())
        options=dict(tolerance=ctx["tolerance_c"],justification=ctx["justification"])
        if self.mode.currentIndex()==0:
            if (not self.confirm.isChecked() or ctx["source_sha256_in_reference"]!=self.source_sha or
                not all(ctx[k] for k in ("software","software_version","settings"))):
                raise ValueError("Provide the matching original image digest, software, version and settings, then confirm orientation")
            ref=v.read_grid(path,**ctx["options"])
            result=v.grid_check(self.grid,ref,extent=ctx["extent"],**options)
            display={k:val for k,val in result.items() if k!="residual"}
        else:
            result=v.worksheet_checks(path,self.grid,self.source_sha,self.profile_sha,**options)
            ref=None
            display={"rows":len(result),"paired_rows":sum(r["paired_count"] for r in result),
                     "comparisons":[{k:r.get(k) for k in ("line","coverage","signed_difference_c","agreement","reason")} for r in result[:100]]}
        if digest(path)!=ctx["reference_sha256"]:
            raise ValueError("Reference changed during comparison")
        self.preview.setPlainText(json.dumps(display,indent=2,ensure_ascii=False))
        self.completed=(ctx,ref,result)

    def _guard(self,path):
        parent=self.parentWidget()
        if parent is not None and hasattr(parent,"guard_output"):
            parent.guard_output(path)

    def save_template(self):
        name,_=W.QFileDialog.getSaveFileName(self,"Write new reference worksheet","spot_box_worksheet.csv","CSV (*.csv)")
        if name:
            self._guard(Path(name))
            v.write_worksheet_template(name)

    def save_report(self):
        if self.completed is None or self._all_settings(self._context())!=self.completed[0]:
            raise ValueError("Compare the current reference and settings first")
        folder=W.QFileDialog.getExistingDirectory(self,"Choose a separate results directory")
        if folder:
            self._guard(Path(folder)/"new-check")
            if Path(folder).resolve().is_relative_to(Path(self.path.text()).resolve().parent):
                raise ValueError("Choose an output directory separate from the reference file")
            ctx,ref,result=self.completed
            if ref is None:
                saved=v.write_worksheet_bundle(folder,result,ctx)
            else:
                saved=v.write_grid_bundle(folder,self.grid,ref,result,ctx)
            self.report_folder=str(saved)
            self.preview.appendPlainText(f"\nSaved comparison\n{saved}")

    def evidence_summary(self):
        if self.completed is None:
            return None
        ctx,ref,result=self.completed
        try:
            current=self._all_settings(self._context())
        except (ValueError,OSError):
            return None
        if current!=ctx:
            return None
        if ref is not None:
            summary={k:result.get(k) for k in ("paired_count","total_count","agreement","coverage","evidence","reason")}
        else:
            paired=[r for r in result if r["paired_count"]]
            scopes={r.get("coverage") for r in paired}
            label=("Selected pixels and boxes checked" if scopes=={"box","spot"} else "Box checked" if
                   scopes=={"box"} else "Selected pixels checked" if scopes else "Computed, unchecked")
            agreement="descriptive only" if ctx["tolerance_c"] is None else "within tolerance"
            if any(r["agreement"]=="outside tolerance" for r in paired):
                agreement,label="outside tolerance","Discrepancy"
            summary={"paired_count":len(paired),"total_count":len(result),"agreement":agreement if paired else "not comparable",
                     "coverage":"worksheet rows","evidence":label,"reason":"" if paired else "NO_VALID_PAIRS"}
        return {**summary,**{k:ctx[k] for k in ("source_sha256","profile_hash","computed_grid_sha256",
              "reader_version","method_version","reference_sha256","tolerance_c","justification")},
              "field_accuracy":"unassessed","report_folder":self.report_folder,
              "replay":{**ctx,"path":str(Path(self.path.text()).resolve()),"kind":"grid" if ref is not None else "worksheet"}}


def open_checks(parent, grid, source_sha256, profile_hash, method_version):
    dialog=CheckDialog(parent,grid,source_sha256,profile_hash,method_version)
    dialog.exec()
    return dialog.evidence_summary()
