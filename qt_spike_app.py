#!/usr/bin/env python3
"""Minimal deterministic Qt6 window for the AT-SPI spike test.
Controls: counter button+label, slider (0-100 @42), Alpha/Beta tabs, line edit."""
import sys
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QMainWindow, QPushButton, QSlider, QTabWidget, QVBoxLayout, QWidget
from PySide6.QtCore import Qt

app = QApplication(sys.argv)
app.setApplicationName("FastAgentQtSpike")
app.setApplicationDisplayName("FastAgent Qt Spike")

win = QMainWindow()
win.setWindowTitle("FastAgent Qt Spike")
central = QWidget()
layout = QVBoxLayout(central)

state = {"count": 0}
label = QLabel("Count: 0")
button = QPushButton("PokeButton")
def poke():
    state["count"] += 1
    label.setText(f"Count: {state['count']}")
button.clicked.connect(poke)

slider = QSlider(Qt.Orientation.Horizontal)
slider.setRange(0, 100)
slider.setValue(42)

tabs = QTabWidget()
tabs.addTab(QLabel("Alpha page"), "Alpha")
tabs.addTab(QLabel("Beta page"), "Beta")

edit = QLineEdit("hello-qt")

layout.addWidget(label)
layout.addWidget(button)
layout.addWidget(slider)
layout.addWidget(tabs)
layout.addWidget(edit)
win.setCentralWidget(central)
win.resize(520, 360)
win.show()
print("READY", flush=True)
sys.exit(app.exec())
