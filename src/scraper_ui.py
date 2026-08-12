import sys
import logging

from PyQt5.QtCore import QThread, pyqtSignal, Qt
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QApplication, QWidget, QLabel, QLineEdit, QPushButton,
    QVBoxLayout, QHBoxLayout, QFrame, QTableWidget,
    QTableWidgetItem, QCheckBox, QMessageBox, QHeaderView,
    QButtonGroup, QProgressBar,
)

from google_map_scrapper import GoogleMapsLeadScraper


# ---------- Styling ----------

STYLESHEET = """
QWidget {
    background: #f4f6fb;
    color: #1f2933;
    font-family: "Segoe UI", "Inter", sans-serif;
    font-size: 10pt;
}

QLabel#title {
    font-size: 20pt;
    font-weight: 600;
    color: #0f172a;
}
QLabel#subtitle {
    font-size: 10pt;
    color: #64748b;
}
QLabel#sectionTitle {
    font-size: 9pt;
    font-weight: 700;
    color: #64748b;
    letter-spacing: 1.5px;
}
QLabel#fieldLabel {
    font-size: 9pt;
    color: #475569;
    font-weight: 500;
}
QLabel#resultCount {
    font-size: 10pt;
    color: #4c6ef5;
    font-weight: 600;
}

QFrame#card {
    background: white;
    border: 1px solid #e2e8f0;
    border-radius: 12px;
}

QLineEdit {
    background: #f8fafc;
    border: 1px solid #e2e8f0;
    border-radius: 8px;
    padding: 8px 12px;
    font-size: 10pt;
    color: #0f172a;
    selection-background-color: #c7d2fe;
}
QLineEdit:focus {
    border: 1.5px solid #4c6ef5;
    background: white;
}

QPushButton {
    background: #eef2ff;
    color: #4338ca;
    border: 1px solid #c7d2fe;
    border-radius: 8px;
    padding: 8px 16px;
    font-weight: 600;
}
QPushButton:hover {
    background: #e0e7ff;
}
QPushButton:pressed {
    background: #c7d2fe;
}
QPushButton:disabled {
    background: #f1f5f9;
    color: #94a3b8;
    border-color: #e2e8f0;
}

QPushButton#primary {
    background: #4c6ef5;
    color: white;
    border: none;
    padding: 10px 22px;
    font-weight: 600;
}
QPushButton#primary:hover  { background: #4263eb; }
QPushButton#primary:pressed{ background: #3b5bdb; }
QPushButton#primary:disabled {
    background: #cbd5e1;
    color: #f1f5f9;
}

QPushButton#danger {
    background: white;
    color: #b91c1c;
    border: 1px solid #fecaca;
    padding: 10px 22px;
    font-weight: 600;
}
QPushButton#danger:hover  { background: #fef2f2; }
QPushButton#danger:pressed{ background: #fee2e2; }

QPushButton#segment {
    background: white;
    color: #475569;
    border: 1px solid #e2e8f0;
    border-radius: 0;
    padding: 8px 14px;
    font-weight: 500;
}
QPushButton#segment:hover   { background: #f8fafc; }
QPushButton#segment:checked {
    background: #4c6ef5;
    color: white;
    border-color: #4c6ef5;
}

QCheckBox { color: #475569; spacing: 8px; }
QCheckBox::indicator {
    width: 16px; height: 16px;
    border: 1px solid #cbd5e1;
    border-radius: 4px;
    background: white;
}
QCheckBox::indicator:checked {
    background: #4c6ef5;
    border: 1px solid #4c6ef5;
    image: none;
}

QTableWidget {
    background: white;
    alternate-background-color: #f8fafc;
    gridline-color: #e2e8f0;
    border: 1px solid #e2e8f0;
    border-radius: 8px;
    selection-background-color: #dbeafe;
    selection-color: #1e3a8a;
}
QHeaderView::section {
    background: #f1f5f9;
    color: #475569;
    padding: 8px 10px;
    border: none;
    border-bottom: 1px solid #e2e8f0;
    font-weight: 600;
}
QTableWidget::item { padding: 8px 6px; }

QProgressBar {
    background: #e2e8f0;
    border: none;
    border-radius: 4px;
    height: 6px;
    text-align: center;
    color: transparent;
}
QProgressBar::chunk {
    background: #4c6ef5;
    border-radius: 4px;
}
"""


# ---------- Worker ----------

class _QtLogHandler(logging.Handler):
    """Forward the scraper's logging output into a Qt signal."""
    def __init__(self, signal):
        super().__init__()
        self.signal = signal

    def emit(self, record):
        try:
            self.signal.emit(self.format(record))
        except Exception:
            pass


class ScraperWorker(QThread):
    log = pyqtSignal(str)
    finished_ok = pyqtSignal(list, str)
    failed = pyqtSignal(str)

    def __init__(self, query, city, max_results, headless, csv_path):
        super().__init__()
        self.query = query
        self.city = city
        self.max_results = max_results
        self.headless = headless
        self.csv_path = csv_path
        self.scraper = None

    def run(self):
        handler = _QtLogHandler(self.log)
        handler.setFormatter(
            logging.Formatter('%(asctime)s  %(levelname)-7s  %(message)s', datefmt='%H:%M:%S')
        )
        root = logging.getLogger()
        root.addHandler(handler)
        try:
            self.scraper = GoogleMapsLeadScraper(headless=self.headless, delay=2)
            leads = self.scraper.search_businesses(
                self.query, self.city,
                max_results=self.max_results,
                incremental_csv=self.csv_path,
            )
            self.finished_ok.emit(leads or [], self.csv_path)
        except Exception as e:
            self.failed.emit(str(e))
        finally:
            root.removeHandler(handler)

    def stop(self):
        if self.scraper:
            try:
                self.scraper.close_driver()
            except Exception:
                pass


# ---------- Helpers ----------

def make_card(title=None):
    """Return (card_frame, inner_layout). Adds a bold section title on top if given."""
    card = QFrame()
    card.setObjectName("card")
    layout = QVBoxLayout(card)
    layout.setContentsMargins(20, 18, 20, 18)
    layout.setSpacing(12)
    if title:
        lbl = QLabel(title.upper())
        lbl.setObjectName("sectionTitle")
        layout.addWidget(lbl)
    return card, layout


def field_label(text):
    lbl = QLabel(text)
    lbl.setObjectName("fieldLabel")
    return lbl


# ---------- Main window ----------

class MainWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Lead Scraper")
        self.resize(1000, 780)
        self.worker = None
        self._build_ui()

    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 24, 28, 24)
        outer.setSpacing(18)

        # Header
        title = QLabel("Lead Scraper")
        title.setObjectName("title")
        subtitle = QLabel("Extract business leads from Google Maps")
        subtitle.setObjectName("subtitle")
        outer.addWidget(title)
        outer.addWidget(subtitle)

        # Search card
        search_card, search_layout = make_card("Search")

        search_layout.addWidget(field_label("What to search for"))
        self.query_edit = QLineEdit("Schools")
        self.query_edit.setPlaceholderText("e.g. Schools, Plumbers, Cafes…")
        search_layout.addWidget(self.query_edit)

        search_layout.addWidget(field_label("City / Location"))
        self.city_edit = QLineEdit("Lucknow")
        self.city_edit.setPlaceholderText("e.g. Lucknow, Mumbai, Bengaluru…")
        search_layout.addWidget(self.city_edit)

        search_layout.addWidget(field_label("How many results"))
        seg_row = QHBoxLayout()
        seg_row.setSpacing(0)
        self.segment_group = QButtonGroup(self)
        self.segment_group.setExclusive(True)
        self._segment_buttons = []
        for i, (label, value) in enumerate([
            ("Top 5", 5), ("Top 10", 10), ("Top 20", 20), ("All", 500),
        ]):
            btn = QPushButton(label)
            btn.setObjectName("segment")
            btn.setCheckable(True)
            btn.setProperty("value", value)
            if i == 0:
                btn.setChecked(True)
            # Rounded ends of the segmented control
            if i == 0:
                btn.setStyleSheet("QPushButton#segment{border-top-left-radius:8px;border-bottom-left-radius:8px;}")
            elif i == 3:
                btn.setStyleSheet("QPushButton#segment{border-top-right-radius:8px;border-bottom-right-radius:8px;}")
            self.segment_group.addButton(btn, i)
            self._segment_buttons.append(btn)
            seg_row.addWidget(btn)
        seg_row.addStretch()
        search_layout.addLayout(seg_row)

        self.headless_cb = QCheckBox("Run headless (no browser window pops up)")
        self.headless_cb.setChecked(True)
        search_layout.addWidget(self.headless_cb)

        # Action buttons
        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        self.start_btn = QPushButton("Start scraping")
        self.start_btn.setObjectName("primary")
        self.start_btn.clicked.connect(self.start)
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.setObjectName("danger")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self.stop)
        btn_row.addWidget(self.start_btn)
        btn_row.addWidget(self.stop_btn)
        btn_row.addStretch()
        search_layout.addLayout(btn_row)

        outer.addWidget(search_card)

        # Progress bar
        self.progress = QProgressBar()
        self.progress.setRange(0, 1)  # inert until running
        self.progress.setValue(0)
        self.progress.setFixedHeight(6)
        outer.addWidget(self.progress)

        # Results card
        results_card, results_layout = make_card()
        header_row = QHBoxLayout()
        results_title = QLabel("RESULTS")
        results_title.setObjectName("sectionTitle")
        self.result_count = QLabel("0 leads")
        self.result_count.setObjectName("resultCount")
        header_row.addWidget(results_title)
        header_row.addStretch()
        header_row.addWidget(self.result_count)
        results_layout.addLayout(header_row)

        self.table = QTableWidget()
        self.table.setColumnCount(4)
        self.table.setHorizontalHeaderLabels(["Name", "Phone", "Website", "Address"])
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        # Keep Website narrow; long URLs get elided with a tooltip showing the full URL.
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Interactive)
        self.table.setColumnWidth(2, 160)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.setTextElideMode(Qt.ElideRight)
        self.table.setWordWrap(False)
        self.table.setMinimumHeight(220)
        results_layout.addWidget(self.table)

        outer.addWidget(results_card, 1)

    # ---------- Actions ----------

    def _selected_max(self):
        for btn in self._segment_buttons:
            if btn.isChecked():
                return int(btn.property("value"))
        return 5

    def start(self):
        query = self.query_edit.text().strip()
        city = self.city_edit.text().strip()
        if not query or not city:
            QMessageBox.warning(self, "Missing input", "Enter both a search term and a city.")
            return

        self.table.setRowCount(0)
        self.result_count.setText("0 leads")
        self.progress.setRange(0, 0)  # indeterminate spinner

        safe = f"{query}_{city}".replace(" ", "_").replace("/", "_")
        csv_path = f"leads_{safe}.csv"

        self.worker = ScraperWorker(
            query=query, city=city,
            max_results=self._selected_max(),
            headless=self.headless_cb.isChecked(),
            csv_path=csv_path,
        )
        self.worker.finished_ok.connect(self._on_done)
        self.worker.failed.connect(self._on_error)
        self.worker.start()

        self.start_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)

    def stop(self):
        if self.worker:
            self.worker.stop()
        self.stop_btn.setEnabled(False)

    def _on_done(self, leads, csv_path):
        self._populate_table(leads)
        self.result_count.setText(f"{len(leads)} lead{'s' if len(leads) != 1 else ''}")
        self.start_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.progress.setRange(0, 1)
        self.progress.setValue(1)

    def _on_error(self, err):
        QMessageBox.critical(self, "Scrape failed", err)
        self.start_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.progress.setRange(0, 1)
        self.progress.setValue(0)

    def _populate_table(self, leads):
        self.table.setRowCount(len(leads))
        for i, lead in enumerate(leads):
            self.table.setItem(i, 0, QTableWidgetItem(str(lead.get('name', ''))))
            self.table.setItem(i, 1, QTableWidgetItem(str(lead.get('phone', ''))))

            website = str(lead.get('website', ''))
            website_item = QTableWidgetItem(website)
            website_item.setToolTip(website)  # full URL on hover
            self.table.setItem(i, 2, website_item)

            self.table.setItem(i, 3, QTableWidgetItem(str(lead.get('address', ''))))


def main():
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLESHEET)
    # Base font
    font = QFont("Segoe UI", 10)
    app.setFont(font)

    win = MainWindow()
    win.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
