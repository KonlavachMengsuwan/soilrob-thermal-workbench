"""Physical profiles, native-grid measurements, validation and export panels."""
from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

import numpy as np
from PySide6 import QtCore as C, QtGui as G, QtWidgets as W
from . import batch, science, validation
from .gui_common import button, row, combo, label, details, table, fill, page, section, displaynum, scientific, save_new_json


PARAMETERS = {
    "emissivity":("Emissivity",0.000001,1),
    "reflected_c":("Reflected apparent (°C)",-273.149999,10000),
    "atmospheric_c":("Atmosphere (°C)",-273.149999,10000),
    "humidity_pct":("Relative humidity (%)",0,100),
    "distance_m":("Object distance (m)",0,1e7),
    "window_enabled":("External window",0,1),
    "window_transmission":("Window transmission",0.000001,1),
    "window_c":("Window (°C)",-273.149999,10000),
}
PRODUCTS = {"metadata":"Metadata / EXIF","display":"Camera display PNG","embedded":"Embedded payload",
            "visible":"Verified RGB","raw_payload":"Thermal payload","counts":"Native counts TIFF",
            "grid_csv":"Temperature CSV","grid_tif":"Temperature TIFF","grid_npy":"Temperature NumPy",
            "mask":"Validity mask","thermal":"Clean thermal PNG","figure":"Labelled figure PNG",
            "pdf":"Labelled figure PDF","pixels":"Long pixel table","metadata_long":"Long metadata","excel":"Excel-friendly table"}


class ControlPages:
    def build_profile(self):
        layout=page(self.tabs,"Profile")
        self.profiles_by_hash={}
        section(layout,"Physical profile")
        self.saved_profile=W.QComboBox()
        self.saved_profile.setAccessibleName("Active physical profile")
        self.saved_profile.currentTextChanged.connect(self.choose_profile)
        layout.addWidget(self.saved_profile)
        self.param_table=table(["Physical input","Recorded","Effective"])
        self.param_table.setMinimumHeight(155)
        layout.addWidget(self.param_table)
        self.profile_name=W.QLineEdit()
        self.profile_name.setPlaceholderText("Alternative profile name")
        self.profile_name.setAccessibleName("Alternative profile name")
        layout.addWidget(self.profile_name)
        self.editors={}
        form=W.QFormLayout()
        layout.addLayout(form)
        for key,(title,minimum,maximum) in PARAMETERS.items():
            toggle=W.QCheckBox(title)
            editor=W.QCheckBox("Enabled") if key=="window_enabled" else W.QDoubleSpinBox()
            if key!="window_enabled":
                editor.setDecimals(6)
                editor.setRange(minimum,maximum)
            editor.setAccessibleName(title+" override value")
            editor.setEnabled(False)
            toggle.toggled.connect(editor.setEnabled)
            self.editors[key]=(toggle,editor)
            form.addRow(toggle,editor)
        self.scope=combo(["This image","Selected files","Session","Whole batch"])
        self.scope.currentIndexChanged.connect(self.update_scope)
        form.addRow("Apply to",self.scope)
        self.scope_label=label()
        layout.addWidget(self.scope_label)
        layout.addWidget(row(button("Preview effect",self.preview_profile),button("Apply profile",self.apply_profile)))
        self.delta=label()
        layout.addWidget(self.delta)
        layout.addWidget(row(button("Save…",self.save_profile),button("Load…",self.load_profile),button("Duplicate",self.duplicate_profile)))
        layout.addWidget(button("Show As recorded",self.reset_profile))
        layout.addStretch()

    def read_spec(self):
        overrides={}
        for key,(cb,w) in self.editors.items():
            if cb.isChecked():
                overrides[key]=w.isChecked() if key=="window_enabled" else w.value()
        name=self.profile_name.text().strip()
        if not name or name.casefold()=="as recorded" or not overrides:
            raise ValueError("Enter an alternative profile name and select at least one physical override.")
        return dict(name=name,overrides=overrides,scope=self.scope.currentText())

    def put_spec(self,spec):
        self.profile_name.setText(spec.get("name",""))
        orig=self.frame.settings if self.frame else {}
        for key,(cb,w) in self.editors.items():
            overrides=spec.get("overrides",{})
            cb.setChecked(key in overrides)
            value=overrides.get(key,orig.get(key))
            if key=="window_enabled":
                w.setChecked(value is True)
            else:
                w.setValue(float(value) if value is not None else w.minimum())

    def refresh_profile(self):
        f=self.frame
        self.saved_profile.blockSignals(True)
        self.saved_profile.clear()
        history=self.profiles_by_hash.get(f.sha256,{}) if f else {}
        self.saved_profile.addItems(["As recorded",*history])
        spec=self.specs.get(f.sha256,{}) if f else {}
        self.saved_profile.setCurrentText(spec.get("name","As recorded"))
        self.saved_profile.blockSignals(False)
        self.put_spec(spec)
        fields=self.active_profile.get("fields",{}) if self.active_profile else {}
        fill(self.param_table,[(PARAMETERS[k][0],v.get("original"),v.get("effective")) for k,v in fields.items()])
        self.update_scope()
        self.delta.clear()
        if spec and self.grid is not None and self.recorded_grid is not None:
            self.show_difference(self.grid)
        elif self.frame and self.grid is None:
            self.delta.setText(f"Temperature unavailable · {self.calc_reason or 'Review the recorded calibration.'}")
        elif spec and self.recorded_grid is None:
            self.delta.setText("The alternative yields a temperature grid. A paired difference needs an as-recorded grid.")

    def choose_profile(self,name):
        if not self.frame or self._building or not name:
            return
        sha=self.frame.sha256
        if name=="As recorded":
            self.specs.pop(sha,None)
        elif name in self.profiles_by_hash.get(sha,{}):
            self.specs[sha]=self.profiles_by_hash[sha][name]
        self.shared_limits=None
        self.refresh()

    def scope_paths(self):
        if not self.frame:
            return []
        if self.scope.currentIndex()==3:
            return list(self.inventory)
        if self.scope.currentIndex()==1:
            return self.selected_paths()
        if self.scope.currentIndex()==2:
            if self.refs:
                here=self.refs.match(self.frame.sha256) or {}
                sid=here.get("session_id")
                if sid:
                    return [p for p,r in self.inventory.items() if (self.refs.match(r["sha"]) or {}).get("session_id")==sid]
            mapping=self.mapping_rows
            sid=mapping.get(self.frame.sha256,{}).get("session")
            if sid:
                return [p for p,r in self.inventory.items() if mapping.get(r["sha"],{}).get("session")==sid]
            return []
        return [self.frame.path]

    def update_scope(self,*_):
        if self._building or not hasattr(self,"scope_label"):
            return
        paths=self.scope_paths()
        hashes={self.inventory[p]["sha"] for p in paths if p in self.inventory and self.inventory[p]["sha"]}
        occurrences=sum(r["sha"] in hashes for r in self.inventory.values())
        self.scope_label.setText(f"{len(hashes)} sources · {occurrences} matching input occurrences" if paths or self.scope.currentIndex()!=2 else
                                 "Load a digest-matched session lookup to select this session.")

    def show_difference(self,alternative):
        diff=science.compare_profiles(self.recorded_grid,alternative)
        self.delta.setText(f"Common valid pixels {diff['valid_count']}  ·  Δ median {displaynum(diff['delta_median_c'])} °C"
                           f"  ·  Δ mean {displaynum(diff['delta_mean_c'])} °C")

    def preview_profile(self):
        if not self.frame:
            return
        try:
            spec=self.read_spec()
            _,grid,_,reason=scientific(self.frame,spec)
            if grid is None or self.recorded_grid is None:
                self.delta.setText(reason or "As-recorded grid unavailable for a paired comparison.")
            else:
                self.show_difference(grid)
        except ValueError as exc:
            self.error(exc)

    def apply_profile(self):
        if not self.frame:
            return
        try:
            spec=self.read_spec()
            science.profile(self.frame.settings,spec["overrides"],spec["name"],spec["scope"])
            targets=self.scope_paths()
            if not targets:
                raise ValueError("The chosen scope has no matching images.")
            if not any(self.inventory[p]["sha"] for p in targets):
                raise ValueError("The chosen sources have no complete digest for profile assignment.")
            # Keep every named physical assumption that was already applied.
            base=spec["name"]
            revision=1
            while any((old:=self.profiles_by_hash.get(self.inventory[p]["sha"],{}).get(spec["name"]))
                      and old["overrides"]!=spec["overrides"] for p in targets):
                revision+=1
                spec["name"]=f"{base} ({revision})"
            # Validate the effective physical settings on every affected source before committing.
            for path in targets:
                r=self.inventory[path]
                if r["sha"]:
                    try:
                        science.profile(r.get("settings",{}),spec["overrides"],spec["name"],spec["scope"])
                    except ValueError as exc:
                        raise ValueError(f"{path.name}: {exc}") from exc
            for path in targets:
                r=self.inventory[path]
                if not r["sha"]:
                    continue
                self.profiles_by_hash.setdefault(r["sha"],{})[spec["name"]]=spec.copy()
                self.specs[r["sha"]]=spec.copy()
            self.shared_limits=None
            self.refresh()
            self.refresh_export()
            self.notice(f"Applied {spec['name']} · {self.scope_label.text()}.")
        except (ValueError,TypeError) as exc:
            self.error(exc)

    def reset_profile(self):
        self.saved_profile.setCurrentText("As recorded")
        self.put_spec({})
        self.delta.clear()

    def duplicate_profile(self):
        if not self.frame:
            return
        source=self.profile_name.text().strip() or "As recorded"
        self.profile_name.setText(source+" copy")
        self.profile_name.selectAll()
        self.profile_name.setFocus()

    def save_profile(self):
        try:
            spec=self.read_spec()
            if self.frame:
                science.profile(self.frame.settings,spec["overrides"],spec["name"],spec["scope"])
            save_new_json(self,"Save a new physical profile",{"schema":"soilrob-profile/1",**spec})
        except (ValueError,OSError) as exc:
            self.error(exc)

    def load_profile(self):
        path,_=W.QFileDialog.getOpenFileName(self,"Load a physical profile","","JSON (*.json)")
        if not path:
            return
        try:
            data=json.loads(Path(path).read_text(encoding="utf-8-sig"))
            if data.get("schema")!="soilrob-profile/1":
                raise ValueError("Unrecognised physical profile format.")
            science.profile(self.frame.settings if self.frame else {},data["overrides"],data["name"])
            self.put_spec(data)
            self.notice("Profile loaded for preview. Apply it to the desired scope.")
        except (OSError,ValueError,KeyError,TypeError) as exc:
            self.error(exc)

    def build_measure(self):
        layout=page(self.tabs,"Measure")
        section(layout,"Native thermal grid")
        self.draw_tool=combo(["Pan","Spot","Rectangle","Polygon"])
        self.draw_tool.currentTextChanged.connect(self.set_drawing)
        layout.addWidget(self.draw_tool)
        self.tool_hint=label("Pan with the mouse. The wheel changes magnification.")
        layout.addWidget(self.tool_hint)
        self.region_list=W.QListWidget()
        self.region_list.setAccessibleName("Frame, camera tools and user regions")
        self.region_list.currentRowChanged.connect(self.selected_measure)
        self.region_list.setMinimumHeight(110)
        layout.addWidget(self.region_list)
        self.stats_table=table(["Statistic","Value"])
        self.stats_table.setMinimumHeight(230)
        layout.addWidget(self.stats_table)
        layout.addWidget(row(button("Edit region…",self.edit_region),button("Remove",self.remove_region)))
        layout.addWidget(row(button("Save template…",self.save_regions),button("Load template…",self.load_regions)))
        layout.addStretch()

    def set_drawing(self,name):
        if name!="Pan" and self.view_mode.currentText() in ("Camera display","Visible RGB","Embedded preview"):
            self.view_mode.setCurrentText("Temperature" if self.grid is not None else "Raw signal")
        self.viewer.set_tool(name)
        self.viewer2.set_tool(name)
        self.tool_hint.setText({"Pan":"Pan with the mouse. The wheel changes magnification.",
                                "Spot":"Click one native pixel.",
                                "Rectangle":"Click two opposite corner pixels. Both clicked pixels are included.",
                                "Polygon":"Click vertices, then double-click or press Enter to finish. Escape clears the draft."}[name])

    def native_shape(self):
        if self.frame:
            plane=self.frame.counts if self.frame.counts is not None else self.frame.candidate_counts
            if plane is not None:
                return plane.shape
        raise ValueError("A decoded native grid is required for this operation.")

    def region_rows(self):
        if not self.frame:
            return []
        result=[("frame",dict(kind="frame",label="Whole frame"),True)]
        for t in self.frame.tools:
            g={**(t.get("geometry") or {}),"kind":t.get("kind"),"label":t.get("label") or t.get("id"),"original":t}
            result.append(("camera",g,bool(t.get("verified"))))
        result.extend(("user",r,True) for r in self.user_regions.get(self.frame.sha256,[]))
        return result

    def overlay_regions(self):
        return [g for src,g,verified in self.region_rows() if verified and g.get("kind") in ("spot","rectangle","polygon")]

    def refresh_measures(self,last=False):
        self.region_list.blockSignals(True)
        index=self.region_list.currentRow()
        self.region_list.clear()
        for src,g,verified in self.region_rows():
            self.region_list.addItem(f"{g['label']}"+(" · "+src if src!="frame" else "")+("" if verified else " · unverified"))
        self.region_list.blockSignals(False)
        self.region_list.setCurrentRow(max(0,min(self.region_list.count()-1,index)) if not last else self.region_list.count()-1)
        self.selected_measure()

    def selected_measure(self,*_):
        rows=self.region_rows()
        i=self.region_list.currentRow()
        values=[]
        if 0<=i<len(rows):
            src,g,verified=rows[i]
            if src=="camera":
                values=[("Camera-reported °C",g["original"].get("reported_c")),("Original parameters",g["original"].get("params"))]
            if verified:
                try:
                    mask=science.region_mask(self.native_shape(),g)
                    values.append(("Selected pixels",int(mask.sum())))
                    if self.grid is not None:
                        s=science.stats(self.grid,mask)
                        values.extend((k.replace("_c"," (°C)").replace("_"," "),displaynum(v,4) if isinstance(v,float) else v) for k,v in s.items() if k!="reason" or v)
                except ValueError as exc:
                    values.append(("Region",str(exc)))
            else:
                values.append(("Geometry","Requires independent verification"))
        fill(self.stats_table,values)

    def add_region(self,region):
        if not self.frame:
            return
        try:
            mask=science.region_mask(self.native_shape(),region)
            if not mask.any():
                raise ValueError("No pixel centres fall in this region.")
            regions=self.user_regions.setdefault(self.frame.sha256,[])
            region={**region,"label":f"{region['kind'].capitalize()} {len(regions)+1}","id":"user_"+uuid4().hex[:12]}
            regions.append(region)
            self.refresh_measures(True)
            self.draw()
            self.notice(f"{region['label']} selected {mask.sum()} pixels.")
        except ValueError as exc:
            self.error(exc)

    def selected_user(self):
        rows=self.region_rows()
        i=self.region_list.currentRow()
        if i<0 or i>=len(rows) or rows[i][0]!="user":
            return None
        return rows[i][1]

    def edit_region(self):
        r=self.selected_user()
        if r is None:
            return self.notice("Select a user region to edit its coordinates.")
        val,ok=W.QInputDialog.getMultiLineText(self,"Edit native region","Label and native coordinates (rectangle end bounds are exclusive)",
                                                json.dumps({k:v for k,v in r.items() if k!="id"},indent=2))
        if not ok:
            return
        try:
            obj=json.loads(val)
            if not isinstance(obj.get("label"),str) or not obj["label"].strip():
                raise ValueError("A region label is required.")
            if obj.get("kind") not in ("spot","rectangle","polygon"):
                raise ValueError("Choose a spot, rectangle or polygon.")
            science.region_mask(self.native_shape(),obj)
            rid=r["id"]
            r.clear()
            r.update(obj,id=rid)
            self.refresh_measures()
            self.draw()
        except (TypeError,KeyError,ValueError,AttributeError) as exc:
            self.error(exc)

    def remove_region(self):
        r=self.selected_user()
        if r is not None:
            self.user_regions[self.frame.sha256].remove(r)
            self.refresh_measures()
            self.draw()

    def save_regions(self):
        if not self.frame:
            return
        try:
            payload=science.region_template(self.native_shape(),self.user_regions.get(self.frame.sha256,[]),self.frame.orientation)
            save_new_json(self,"Save native regions and masks",payload)
        except (ValueError,OSError) as exc:
            self.error(exc)

    def load_regions(self):
        if not self.frame:
            return
        path,_=W.QFileDialog.getOpenFileName(self,"Select native region template","","JSON (*.json)")
        if not path:
            return
        try:
            template=json.loads(Path(path).read_text(encoding="utf-8-sig"))
            regions=science.restore_template(template,self.native_shape(),self.frame.orientation)
            for region in regions:
                region["id"]="user_"+uuid4().hex[:12]
                region.setdefault("label",region["kind"].capitalize())
            self.user_regions.setdefault(self.frame.sha256,[]).extend(regions)
            self.refresh_measures()
            self.draw()
            self.notice(f"Loaded {len(regions)} regions in native coordinates. Ground correspondence is unassessed.")
        except (ValueError,KeyError,OSError,TypeError) as exc:
            self.error(exc)


    def build_check(self):
        layout=page(self.tabs,"Check")
        section(layout,"Check against FLIR")
        layout.addWidget(button("Open first-box reference CSV…",self.load_references))
        self.ref_summary=label("No reference table loaded.")
        layout.addWidget(self.ref_summary)
        self.use_tolerance=W.QCheckBox("Apply an agreement tolerance")
        self.tol=W.QDoubleSpinBox()
        self.tol.setDecimals(5)
        self.tol.setSuffix(" °C")
        self.tol.setRange(0,1000)
        self.tol.setEnabled(False)
        self.use_tolerance.toggled.connect(self.tol.setEnabled)
        self.justification=W.QLineEdit()
        self.justification.setPlaceholderText("Justification for this tolerance")
        self.justification.setAccessibleName("Tolerance justification")
        layout.addWidget(row(self.use_tolerance,self.tol))
        layout.addWidget(self.justification)
        self.frozen=W.QCheckBox("Decoder and criteria frozen for evaluation")
        layout.addWidget(self.frozen)
        self.freeze_note=W.QLineEdit()
        self.freeze_note.setAccessibleName("Frozen decoder and criteria")
        self.freeze_note.setPlaceholderText("Record the fixed decoder and comparison criteria")
        self.freeze_note.setEnabled(False)
        self.frozen.toggled.connect(self.freeze_note.setEnabled)
        layout.addWidget(self.freeze_note)
        self.check_summary=label()
        layout.addWidget(self.check_summary)
        self.check_details=table(["First-box comparison","Value"])
        self.check_details.setMinimumHeight(190)
        layout.addWidget(self.check_details)
        self.independent=button("Independent grid or worksheet…",self.open_independent)
        layout.addWidget(self.independent)
        layout.addWidget(button("Use independent raw-count evidence…",self.load_raw_evidence))
        layout.addWidget(button("Use verified camera geometry…",self.load_geometry_evidence))
        layout.addWidget(label("Verify software, settings, source digest and native coordinates in the reference program."))
        for signal in (self.tol.valueChanged,self.use_tolerance.toggled,self.justification.textChanged,self.frozen.toggled,self.freeze_note.textChanged):
            signal.connect(self.change_check)
        layout.addStretch()

    def change_check(self,*_):
        if not self._building:
            self.refresh_check()
            self.draw()

    def load_references(self):
        path,_=W.QFileDialog.getOpenFileName(self,"Select AX8 first-box reference table","","CSV (*.csv)")
        if not path:
            return
        try:
            self.refs=validation.ReferenceTable.load(path)
            self.ref_path=str(Path(path).resolve())
            self.refresh()
        except (ValueError,OSError) as exc:
            self.error(exc)

    def check_options(self):
        tol=self.tol.value() if self.use_tolerance.isChecked() else None
        note=self.justification.text().strip()
        if tol is not None and not note:
            raise ValueError("Record a justification before using a tolerance.")
        if self.frozen.isChecked() and not self.freeze_note.text().strip():
            raise ValueError("Record the frozen decoder and comparison criteria before evaluating the held-out set.")
        return dict(tolerance=tol,justification=note,evaluation_frozen=self.frozen.isChecked())

    def refresh_check(self):
        if self._building:
            return
        f=self.frame
        refs=self.refs
        self.independent.setEnabled(f is not None)
        if refs:
            digests={r["sha"] for r in self.inventory.values()}
            used=sum(bool(refs.match(k)) for k in digests)
            self.ref_summary.setText(f"{Path(self.ref_path).name} · {len(refs.rows)} rows · {used} unique source matches"
                                     f" · {len(refs.unused(digests))} unused rows · {len(refs.issues)} lookup issues")
        if not f:
            self.evidence="Unassessed"
            self.check_summary.setText("Select an image to inspect its evidence.")
            fill(self.check_details,[])
            return
        match=refs.match(f.sha256) if refs else None
        tool=next((t for t in f.tools if t.get("is_first_box")), {})
        mean=None
        if self.grid is not None and tool.get("geometry") and tool.get("verified"):
            try:
                mask=science.region_mask(self.grid.shape,{**tool["geometry"],"kind":tool["kind"]})
                mean=science.stats(self.grid,mask)["mean_c"]
            except ValueError:
                pass
        try:
            shape=self.grid.shape if self.grid is not None else (f.counts.shape if f.counts is not None else None)
            result=validation.box_check(match,mean,geometry_verified=bool(tool.get("verified")),
                         as_recorded=f.sha256 not in self.specs, settings_equivalent=bool(tool.get("local_settings_verified")),
                         native_shape=shape, **self.check_options())
            if not match and refs:
                result["reason"]=refs.match_reason(f.sha256,f.path.name)
        except ValueError as exc:
            result={"reason":str(exc)}
        self.check_row=result
        self.evidence=result.get("evidence","Unassessed")
        if not result.get("paired_count"):
            self.evidence="Computed, unchecked" if self.grid is not None else "Raw only" if f.counts is not None else "Unassessed"
        self.check_summary.setText(f"Raw grid decoded   {'Yes' if f.counts is not None else 'No'}\n"
                                   f"Reference agreement   {result.get('agreement','Unassessed')}\n"
                                   "Independent field accuracy   Unassessed")
        keys=("group","pilot_order","reference_mean_c","workbook_mean_c","computed_first_box_mean_c",
              "signed_difference_c","agrees_at_displayed_tenth","paired_count","reason","tilde_warning",
              "tolerance_c","justification","method_version","obs_id","point_id","session_id","image_id","review_status")
        fill(self.check_details,[(k.replace("_"," "),result[k]) for k in keys if k in result])
        independent=self.independent_checks.get(self.independent_key())
        if independent:
            self.evidence=independent["evidence"]
            self.check_summary.setText(self.check_summary.text()+
                f"\nIndependent {independent['coverage']} · {independent['paired_count']} pairs · {independent['agreement']}\n"+
                f"Tolerance (°C) {displaynum(independent.get('tolerance_c'))} · {independent['method_version']}")

    def independent_key(self):
        if self.grid is None or not self.frame:
            return None
        return (self.frame.sha256,self.active_profile["profile_hash"],validation.grid_digest(self.grid),
                self.frame.metadata.get("reader_version"),science.METHOD_VERSION,science.digest_json(self.frame.tools))

    def open_independent(self):
        if self.frame:
            from .validation_ui import open_checks
            result=open_checks(self,self.grid,self.frame.sha256,(self.active_profile or {}).get("profile_hash",""),science.METHOD_VERSION)
            key=self.independent_key()
            if result and key and tuple(result.get(k) for k in ("source_sha256","profile_hash","computed_grid_sha256","reader_version","method_version"))==key[:5]:
                self.independent_checks[key]=result
                self.change_check()

    def load_raw_evidence(self):
        if self.frame:
            name,_=W.QFileDialog.getOpenFileName(self,"Select digest-bound native count evidence","","Count evidence (*.json)")
            if name:
                self.raw_references[self.frame.sha256]=str(Path(name).resolve())
                self.scan([self.frame.path],retry=True)

    def load_geometry_evidence(self):
        if self.frame:
            name,_=W.QFileDialog.getOpenFileName(self,"Select verified camera-tool geometry","","Geometry evidence (*.json)")
            if name:
                self.geometry_evidence[self.frame.sha256]=str(Path(name).resolve())
                self.scan([self.frame.path],retry=True)

    def build_export(self):
        layout=page(self.tabs,"Export")
        section(layout,"Batch products")
        self.preset=combo(list(batch.PRESETS))
        self.preset.setCurrentText("Research data")
        self.preset.currentTextChanged.connect(self.apply_preset)
        layout.addWidget(self.preset)
        self.subset=combo(["All queued images","Diagnostic reference set (01–10)","Held-out evaluation set"])
        self.subset.setAccessibleName("Batch selection")
        self.subset.currentIndexChanged.connect(self.refresh_export)
        layout.addWidget(self.subset)
        self.product_boxes={}
        grid=W.QGridLayout()
        layout.addLayout(grid)
        for i,(key,title) in enumerate(PRODUCTS.items()):
            cb=W.QCheckBox(title)
            self.product_boxes[key]=cb
            grid.addWidget(cb,i//2,i%2)
            cb.toggled.connect(self.refresh_export)
        self.export_preview=label()
        layout.addWidget(self.export_preview)
        self.skips=details()
        self.skips.setAccessibleName("Skipped export items and reasons")
        self.skips.setMaximumHeight(100)
        layout.addWidget(self.skips)
        self.destination=label(self.output_dir or "Choose a separate output directory.")
        layout.addWidget(self.destination)
        layout.addWidget(button("Choose output directory…",self.choose_output))
        self.export_button=button("Export batch",self.export_batch)
        self.export_button.setObjectName("primary")
        layout.addWidget(self.export_button)
        self.export_result=label()
        layout.addWidget(self.export_result)
        layout.addWidget(row(button("Resume run…",self.resume_run),button("Open results folder",self.open_results)))
        section(layout,"Acquisition lookup")
        self.mapping_path=""
        self.mapping_rows={}
        self.mapping_label=label("Optional campaign, session and plot mapping.")
        layout.addWidget(self.mapping_label)
        layout.addWidget(button("Open manual mapping CSV…",self.set_mapping))
        self.dpi=W.QSpinBox()
        self.dpi.setRange(72,600)
        self.dpi.setValue(220)
        layout.addWidget(row(label("Figure resolution (DPI)"),self.dpi))
        layout.addStretch()

    def set_mapping(self):
        name,_=W.QFileDialog.getOpenFileName(self,"Select manual source mapping","","CSV (*.csv)")
        if name:
            try:
                self.mapping_rows=batch.campaign_lookup(name)
                self.mapping_path=str(Path(name).resolve())
                self.mapping_label.setText(f"{Path(name).name} · {len(self.mapping_rows)} mapped sources")
                self.update_scope()
            except (ValueError,OSError) as exc:
                self.error(exc)

    def apply_preset(self,*_):
        keys=set(batch.PRESETS[self.preset.currentText()])
        for key,cb in self.product_boxes.items():
            cb.blockSignals(True)
            cb.setChecked(key in keys)
            cb.blockSignals(False)
        self.refresh_export()

    def preview_products(self):
        nbytes={k:0 for k in PRODUCTS}
        count={k:0 for k in PRODUCTS}
        reasons={}
        occurrences=0
        for path,r in self.inventory.items():
            if self.subset.currentIndex():
                match=self.refs.match(r["sha"]) if self.refs else None
                order=str((match or {}).get("pilot_order",""))
                diagnostic=order.isdecimal() and 1<=int(order)<=10
                if not match or (self.subset.currentIndex()==1)!=diagnostic:
                    continue
            occurrences+=1
            h,w=r["shape"] or (0,0)
            pix=h*w
            alternatives=list(self.profiles_by_hash.get(r["sha"],{}).values())
            eligible=int(r["temp"])
            for spec in alternatives:
                if r["counts"] and r.get("encoding")=="flir-planck-signal":
                    try:
                        prof=science.profile(r["settings"],spec["overrides"],spec["name"],spec["scope"])
                        science.convert(np.zeros((1,1),dtype=np.uint16),r["calibration"],prof["effective"])
                        eligible+=1
                    except ValueError:
                        pass
            npf=1+len(alternatives)
            display=r["display_size"]
            visible=r["visible_size"]
            candidates=(not r["counts"] and bool(r["shape"]))
            amounts=dict(metadata=(2,20000),display=(int(bool(display)),int(np.prod(display or (0,0)))*3),
                         embedded=(int(bool(r["embedded_bytes"])),r["embedded_bytes"]),
                         visible=(int(bool(visible)),int(np.prod(visible or (0,0)))*3),
                         raw_payload=(int(bool(r["raw_bytes"])),r["raw_bytes"]),
                         counts=(int(r["counts"])+2*int(candidates),2*pix),metadata_long=(1,22000),
                         pixels=(npf*int(r["counts"]),pix*220),
                         grid_csv=(eligible,pix*19),grid_tif=(eligible,pix*4),grid_npy=(eligible,pix*8),
                         mask=(eligible,pix),thermal=(eligible,pix*3),figure=(eligible,320000),pdf=(eligible,55000))
            for k,(n,b) in amounts.items():
                count[k]+=n
                nbytes[k]+=n*b
                requested=self.product_boxes[k].isChecked()
                temp_product=k in ("grid_csv","grid_tif","grid_npy","mask","thermal","figure","pdf")
                if requested and (not n or (temp_product and n<npf)):
                    rawreason=r["statuses"].get("raw","Unavailable")
                    reason=(r["reason"] or "Profile unavailable") if temp_product else (
                        r["statuses"].get("rgb","Unavailable") if k in ("visible","embedded") else rawreason if k in ("raw_payload","counts","pixels") else "Display unavailable")
                    reasons.setdefault((path.name,reason),[]).append(k)
        count["excel"]=int(bool(occurrences))
        nbytes["excel"]=800*occurrences
        return count,nbytes,reasons

    def refresh_export(self,*_):
        if self._building or not hasattr(self,"skips"):
            return
        count,size,skip=self.preview_products()
        keys=[k for k,cb in self.product_boxes.items() if cb.isChecked()]
        for key,cb in self.product_boxes.items():
            cb.setText(f"{PRODUCTS[key]}  ({count[key]})")
        total=sum(count[k] for k in keys)
        estimated=sum(size[k] for k in keys)/1024**2
        self.export_preview.setText(f"{total} selected product files · about {estimated:.1f} MiB before compression\nRun tables, region masks and sidecars are additional.")
        self.skips.setPlainText("\n".join(f"{path} · {', '.join(items)} · {why}" for (path,why),items in skip.items())
                                or "Selected products available for all queued inputs." if self.inventory else "Add input files for an export preview.")
        self.export_button.setEnabled(bool(self.inventory))

    def choose_output(self):
        name=W.QFileDialog.getExistingDirectory(self,"Select a separate output directory",self.output_dir)
        if name:
            try:
                self.guard_output(Path(name))
            except ValueError as exc:
                self.error(exc)
                return
            self.output_dir=name
            self.prefs.setValue("output",name)
            self.destination.setText(name)

    def batch_config(self):
        profiles={}
        for sha,entries in self.profiles_by_hash.items():
            for spec in entries.values():
                key=json.dumps(spec,sort_keys=True)
                profiles.setdefault(key,{**spec,"hashes":[]})["hashes"].append(sha)
        try:
            render=self.render_settings()
        except ValueError as exc:
            if any(self.product_boxes[k].isChecked() for k in ("thermal","figure","pdf")):
                raise ValueError(f"{exc} Correct the display limits or deselect rendered figures to export numerical products.") from exc
            render={"mode":"auto","display_settings_applied":False,"unused_display_issue":str(exc)}
        render.update(labels=self.labels.isChecked(),extrema=self.marks.isChecked(),
                      contours=[self.threshold.value()] if self.isotherm.isChecked() else [],dpi=self.dpi.value())
        eligible=set()
        for r in self.inventory.values():
            spec_list=[{"name":"As recorded"},*self.profiles_by_hash.get(r["sha"],{}).values()]
            for spec in spec_list:
                try:
                    prof=science.profile(r.get("settings",{}),spec.get("overrides"),spec["name"],spec.get("scope","image"))
                except ValueError:
                    continue
                eligible.add((r["sha"],prof["profile_hash"]))
        replay=[{**entry["replay"],"geometry_hash":key[5]} for key,entry in self.independent_checks.items()
                if key[:2] in eligible and entry.get("replay")]
        conf=dict(recursive=self.recursive.isChecked(),input_roots=sorted(str(p) for p in self.roots),
                  preset=self.preset.currentText(),products=[k for k,cb in self.product_boxes.items() if cb.isChecked()],
                  profiles=list(profiles.values()),regions=self.user_regions,render=render,
                  companions=self.companions,raw_references=self.raw_references,
                  camera_geometry=self.geometry_evidence,independent_checks=replay,**self.check_options())
        if self.tool_path:
            conf["exiftool"]=self.tool_path
        if self.ref_path:
            conf["references"]=self.ref_path
        if self.mapping_path:
            conf["campaign_mapping"]=self.mapping_path
        if self.frozen.isChecked():
            conf["freeze_note"]=self.freeze_note.text().strip()
        if self.subset.currentIndex():
            conf["subset"]=["all","diagnostic","evaluation"][self.subset.currentIndex()]
        # Snapshot mutable widgets' data before starting a worker.
        return json.loads(json.dumps(conf))

    def export_batch(self,checked=False,resume=None):
        if not self.inventory:
            return self.notice("Add source files before exporting.")
        if self.job:
            return self.notice("Wait for the current task before exporting.")
        if not self.output_dir:
            self.choose_output()
        if not self.output_dir:
            return
        try:
            output=Path(self.output_dir)
            self.guard_output(output)
            config=self.batch_config()
        except (ValueError,OSError) as exc:
            self.error(exc)
            return
        sources=list(self.inventory)
        def work(sig,stop):
            return batch.run_batch(sources,output,config,cancel=stop.is_set,progress=sig.progress.emit,resume=resume)
        def done(path):
            if path:
                self.last_run=Path(path)
                info=json.loads((self.last_run/"run.json").read_text(encoding="utf-8-sig"))
                self.show_run_result(info)
                self.destination.setText(str(self.last_run))
        self.do(work,done)

    def resume_run(self):
        name=W.QFileDialog.getExistingDirectory(self,"Select an interrupted SoilRob run",self.output_dir)
        if name:
            run=Path(name).resolve()
            try:
                if not (run/".soilrob-run").is_file():
                    raise ValueError("Select a folder created by SoilRob Thermal Workbench.")
                state=batch.load_json(run/"run.json")
                selected=state.get("selection") or [r["source"] for r in state["inputs"]]
            except (OSError,ValueError,TypeError,KeyError) as exc:
                self.error(exc)
                return
            def work(sig,stop):
                return batch.run_batch(selected,run.parent,state["config"],cancel=stop.is_set,
                                       progress=sig.progress.emit,resume=run)
            def done(path):
                if path:
                    self.last_run=Path(path)
                    self.destination.setText(str(path))
                    self.show_run_result(batch.load_json(run/'run.json'))
            self.do(work,done)

    def show_run_result(self,state):
        counts=state.get("counts",{})
        status=state.get("status","Recorded").replace("_"," ").capitalize()
        self.export_result.setText(f"{status} · {counts.get('processed_occurrences',0)} of "
               f"{counts.get('selected_occurrences',0)} inputs processed · {counts.get('failed_occurrences',0)} failed\n"
               f"Decoded count grids: {counts.get('verified_count_planes',0)} · "
               f"Temperature results: {counts.get('temperature_results',0)}\nSee issues.csv for skipped products and validation.html for evidence.")
        self.notice(f"{status} · {self.last_run}")

    def open_results(self):
        if self.last_run and self.last_run.is_dir():
            G.QDesktopServices.openUrl(C.QUrl.fromLocalFile(str(self.last_run)))
        else:
            self.notice("Export a batch to open its results folder.")

