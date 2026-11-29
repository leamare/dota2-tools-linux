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
            "directly from compiled map resources. No custom game or console log is used.")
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
        if not map_name or not out:
            QtWidgets.QMessageBox.warning(self, "Map Metadata", "Choose a map and an output folder.")
            return
        self.app.work(
            lambda: mapmetadata.export(self.app.tools, self.addon(), map_name, out, self.app.say),
            lambda result: result and self.app.log(f"done: map metadata in {result}"),
            notify=f"Map Metadata export of {map_name}")
