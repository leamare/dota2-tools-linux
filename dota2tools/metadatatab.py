"""The launcher's Map Metadata tab (mapmetadata.py does the work)."""
import subprocess
from pathlib import Path

from . import mapmetadata
from . import maprender as mr
from .gui import QtWidgets, path_row

BASE = "(base game)"


class MetadataTab(QtWidgets.QWidget):
    def __init__(self, app):
        super().__init__()
        self.app = app
        tools = app.tools
        layout = QtWidgets.QVBoxLayout(self)
        intro = QtWidgets.QLabel(
            "Exports navigation, elevation, entities, neutral camps, creep routes, no-ward areas and river flow "
            "directly from compiled map resources. Optional camp compositions use the Windows binary or a live addon capture.")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        group = QtWidgets.QGroupBox("Map")
        form = QtWidgets.QFormLayout(group)
        self.c_addon = QtWidgets.QComboBox()
        render_addon = tools.settings["render"]["render_addon"]
        self.c_addon.addItems([BASE] + [a for a in tools.addons() if a != render_addon])
        form.addRow("Addon", self.c_addon)
        self.c_map = QtWidgets.QComboBox()
        self.c_map.setEditable(True)
        form.addRow("Map", self.c_map)
        self.c_grid = QtWidgets.QComboBox()
        for size in mapmetadata.GRID_STEPS:
            self.c_grid.addItem(f"{size} units (native)" if size == 64 else f"{size} units", None if size == 64 else size)
        self.c_grid.setCurrentIndex(mapmetadata.GRID_STEPS.index(64))
        self.c_grid.setToolTip("Cell size of the exported grids (navigation, elevation, no-ward areas, pictures). "
                               "Native is the map's own navigation grid; finer cells copy the navigation cell "
                               "they lie in, coarser ones are passable where at least half of what they cover is.")
        form.addRow("Grid size", self.c_grid)
        self.c_neutrals = QtWidgets.QComboBox()
        self.c_neutrals.addItem("Auto (inject script and observe live spawns)", "auto")
        self.c_neutrals.addItem("Off", "off")
        self.c_neutrals.addItem("Based on Windows server binary", "binary")
        self.c_neutrals.addItem("Inject script and observe live spawns", "inject")
        self.c_neutrals.setToolTip("Auto and Inject spawn every camp group and difficulty in a temporary addon on "
                                   "a hidden display and record the exact units: a base map runs itself there, an "
                                   "addon's is replaced by stock Dota's. Steam must be running. Binary reads the "
                                   "stock camp rosters from the Windows server binary offline. The selected addon "
                                   "is never run or modified.")
        form.addRow("Inject neutral groups", self.c_neutrals)
        layout.addWidget(group)

        group = QtWidgets.QGroupBox("Output")
        form = QtWidgets.QFormLayout(group)
        row, self.e_out = path_row()
        form.addRow("Folder", row)
        note = QtWidgets.QLabel(
            "Writes data/, mapdata_converted.json, metadata.json and img/. Runtime combat statistics and "
            "neutral upgrade timing are not invented when the map does not contain them.")
        note.setWordWrap(True)
        form.addRow(note)
        layout.addWidget(group)
        layout.addStretch(1)

        buttons = QtWidgets.QHBoxLayout()
        export = QtWidgets.QPushButton("Export metadata")
        export.setDefault(True)
        export.clicked.connect(self.export)
        buttons.addWidget(export)
        buttons.addStretch(1)
        open_button = QtWidgets.QPushButton("Open output")
        open_button.clicked.connect(lambda: subprocess.Popen(["xdg-open", self.e_out.text()]))
        buttons.addWidget(open_button)
        layout.addLayout(buttons)

        self.c_addon.currentTextChanged.connect(lambda _text: self.fill_maps())
        self.c_map.currentTextChanged.connect(lambda _text: self.map_changed())
        self.fill_maps()

    def addon(self):
        text = self.c_addon.currentText()
        return "" if text == BASE else text

    def fill_maps(self):
        self.c_map.blockSignals(True)
        self.c_map.clear()
        self.c_map.addItems(mr.suggested_maps(self.app.tools, self.addon()))
        self.c_map.blockSignals(False)
        self.map_changed()

    def map_changed(self):
        map_name = self.c_map.currentText()
        if map_name:
            base = Path.home() / "Pictures" / "dota2-map-metadata" / (self.addon() or "dota")
            self.e_out.setText(str(base / map_name))

    def export(self):
        map_name, out = self.c_map.currentText().strip(), self.e_out.text().strip()
        cell = self.c_grid.currentData()
        if not map_name or not out:
            QtWidgets.QMessageBox.warning(self, "Map Metadata", "Choose a map and an output folder.")
            return
        self.app.work(
            lambda: mapmetadata.export(self.app.tools, self.addon(), map_name, out, self.app.say, cell=cell,
                                       neutrals=self.c_neutrals.currentData()),
            lambda result: result and self.app.log(f"done: map metadata in {result}"),
            notify=f"Map Metadata export of {map_name}")
