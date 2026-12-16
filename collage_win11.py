from __future__ import annotations

import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from PIL import Image, ImageOps
from PySide6.QtCore import Qt, QRectF, QPointF, QMimeData
from PySide6.QtGui import QAction, QColor, QDrag, QImage, QKeySequence, QPainter, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSlider,
    QSpinBox,
    QSplitter,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)

SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}
MIN_PX = 16
MAX_PX = 4000


def pil_to_qpixmap(pil_img: Image.Image) -> QPixmap:
    rgba = pil_img.convert("RGBA")
    w, h = rgba.size
    data = rgba.tobytes("raw", "RGBA")
    qimg = QImage(data, w, h, w * 4, QImage.Format.Format_RGBA8888)
    return QPixmap.fromImage(qimg.copy())


class CollageCanvas(QWidget):
    """Interactive Windows 11 canvas supporting file/folder drops and tile reordering."""

    def __init__(self, app_window: WindowsCollageApp) -> None:
        super().__init__(app_window)
        self.app_window = app_window
        self.setAcceptDrops(True)
        self.setMinimumSize(500, 380)

        self.slot_rects: List[Tuple[int, QRectF]] = []
        self.drag_source_idx: Optional[int] = None
        self.drag_hover_idx: Optional[int] = None
        self.external_hover = False
        self.press_pos: Optional[QPointF] = None
        self.tile_cache: Dict[Tuple[Path, int, int], QPixmap] = {}

    def clear_cache(self) -> None:
        self.tile_cache.clear()

    def _get_scaled_tile(self, path: Path, w: int, h: int) -> QPixmap:
        key = (path, w, h)
        if key not in self.tile_cache:
            with Image.open(path) as raw:
                oriented = ImageOps.exif_transpose(raw).convert("RGBA")
                resized = oriented.resize((max(1, w), max(1, h)), resample=Image.Resampling.BILINEAR)
                self.tile_cache[key] = pil_to_qpixmap(resized)
        return self.tile_cache[key]

    def _slot_at(self, pos: QPointF) -> Optional[int]:
        for idx, rect in self.slot_rects:
            if rect.contains(pos):
                return idx
        return None

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        self.slot_rects.clear()

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        painter.fillRect(self.rect(), QColor("#181a1f"))

        rows, cols, cell_w, cell_h = self.app_window.current_grid_params()
        total_w = max(1, cols * cell_w)
        total_h = max(1, rows * cell_h)
        max_slots = rows * cols

        margin = 24
        avail_w = max(40, self.width() - 2 * margin)
        avail_h = max(40, self.height() - 2 * margin)
        scale = min(avail_w / total_w, avail_h / total_h)

        disp_w = max(12, int(cell_w * scale))
        disp_h = max(12, int(cell_h * scale))
        grid_w = disp_w * cols
        grid_h = disp_h * rows

        ox = (self.width() - grid_w) / 2.0
        oy = (self.height() - grid_h) / 2.0

        is_white = self.app_window.bg_combo.currentText() == "White"
        backdrop_color = QColor("#ffffff") if is_white else QColor("#262930")
        painter.fillRect(QRectF(ox, oy, grid_w, grid_h), backdrop_color)

        paths = self.app_window.image_paths
        selected = self.app_window.selected_index

        for idx in range(max_slots):
            r, c = divmod(idx, cols)
            rect = QRectF(ox + c * disp_w, oy + r * disp_h, disp_w, disp_h)
            self.slot_rects.append((idx, rect))

            if idx < len(paths):
                img_path = paths[idx]
                pix = self._get_scaled_tile(img_path, disp_w, disp_h)
                painter.drawPixmap(rect.toRect(), pix)

                badge_rect = QRectF(rect.left() + 4, rect.top() + 4, min(rect.width() - 8, 175), 20)
                painter.fillRect(badge_rect, QColor(0, 0, 0, 165))
                painter.setPen(QColor("#ffffff"))
                painter.drawText(
                    badge_rect.adjusted(6, 0, -4, 0),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                    f"#{idx + 1} {img_path.name}"[:24],
                )
            else:
                painter.setPen(QColor("#777c88") if is_white else QColor("#9ba1b0"))
                painter.drawText(
                    rect,
                    Qt.AlignmentFlag.AlignCenter,
                    f"Empty\n(Row {r + 1}, Col {c + 1})",
                )

            border_color = QColor("#464b57")
            border_width = 1.0
            if idx == selected:
                border_color = QColor("#38bdf8")
                border_width = 3.0
            if idx == self.drag_source_idx:
                border_color = QColor("#f59e0b")
                border_width = 3.0
            elif idx == self.drag_hover_idx:
                border_color = QColor("#22c55e")
                border_width = 3.5

            painter.setPen(QPen(border_color, border_width))
            painter.drawRect(rect)

        if self.external_hover:
            painter.setPen(QPen(QColor("#38bdf8"), 4, Qt.PenStyle.DashLine))
            painter.drawRect(self.rect().adjusted(6, 6, -6, -6))

        painter.end()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position()
            self.press_pos = pos
            idx = self._slot_at(pos)
            if idx is not None and idx < len(self.app_window.image_paths):
                self.drag_source_idx = idx
                self.app_window.set_selected_index(idx)
                self.update()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if (
            self.drag_source_idx is not None
            and self.press_pos is not None
            and (event.buttons() & Qt.MouseButton.LeftButton)
        ):
            if (event.position() - self.press_pos).manhattanLength() >= QApplication.startDragDistance():
                drag = QDrag(self)
                mime = QMimeData()
                mime.setText(f"collage-slot:{self.drag_source_idx}")
                drag.setMimeData(mime)

                paths = self.app_window.image_paths
                if 0 <= self.drag_source_idx < len(paths):
                    thumb = self._get_scaled_tile(paths[self.drag_source_idx], 110, 82)
                    drag.setPixmap(thumb)

                drag.exec(Qt.DropAction.MoveAction)
                self.drag_source_idx = None
                self.drag_hover_idx = None
                self.press_pos = None
                self.update()
        super().mouseMoveEvent(event)

    def dragEnterEvent(self, event) -> None:
        mime = event.mimeData()
        if mime.hasUrls() or mime.text().startswith("collage-slot:"):
            self.external_hover = mime.hasUrls()
            event.acceptProposedAction()
            self.update()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:
        mime = event.mimeData()
        if mime.hasUrls():
            self.external_hover = True
            event.acceptProposedAction()
            self.update()
        elif mime.text().startswith("collage-slot:") and self.drag_source_idx is not None:
            hover_idx = self._slot_at(event.position())
            if hover_idx != self.drag_hover_idx:
                self.drag_hover_idx = hover_idx
                self.update()
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event) -> None:
        self.external_hover = False
        self.drag_hover_idx = None
        self.update()
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:
        self.external_hover = False
        target_idx = self._slot_at(event.position())
        mime = event.mimeData()

        if mime.hasUrls():
            dropped_paths = [Path(url.toLocalFile()) for url in mime.urls() if url.isLocalFile()]
            self.app_window.ingest_paths(dropped_paths, insert_at=target_idx)
            event.acceptProposedAction()
        elif mime.text().startswith("collage-slot:") and self.drag_source_idx is not None:
            src_idx = self.drag_source_idx
            if target_idx is not None and target_idx != src_idx:
                self.app_window.reorder_photos(src_idx, target_idx)
            event.acceptProposedAction()
        else:
            event.ignore()

        self.drag_source_idx = None
        self.drag_hover_idx = None
        self.press_pos = None
        self.update()


class WindowsCollageApp(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Lossless Photo Collage Builder — Windows 11")
        self.resize(1280, 820)
        self.setAcceptDrops(True)

        self.image_paths: List[Path] = []
        self.selected_index: Optional[int] = None
        self._syncing_ratio = False

        self._build_ui()
        self._connect_signals()
        self._refresh_ui()

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(8, 8, 8, 6)
        root_layout.setSpacing(8)

        top_bar = QHBoxLayout()
        top_bar.setSpacing(8)

        photos_box = QGroupBox("1. Photos (Drop onto Window)")
        photos_lay = QHBoxLayout(photos_box)
        self.btn_folder = QPushButton("Folder...")
        self.btn_add = QPushButton("Add Photos...")
        self.btn_clear = QPushButton("Clear")
        photos_lay.addWidget(self.btn_folder)
        photos_lay.addWidget(self.btn_add)
        photos_lay.addWidget(self.btn_clear)
        top_bar.addWidget(photos_box)

        grid_box = QGroupBox("2. Grid & Empty Slot")
        grid_lay = QHBoxLayout(grid_box)
        self.rows_spin = QSpinBox()
        self.rows_spin.setRange(1, 20)
        self.rows_spin.setValue(2)
        self.rows_spin.setPrefix("Rows: ")

        self.cols_spin = QSpinBox()
        self.cols_spin.setRange(1, 20)
        self.cols_spin.setValue(2)
        self.cols_spin.setPrefix("Cols: ")

        self.bg_combo = QComboBox()
        self.bg_combo.addItems(["Transparent", "White"])

        grid_lay.addWidget(self.rows_spin)
        grid_lay.addWidget(self.cols_spin)
        grid_lay.addWidget(self.bg_combo)
        top_bar.addWidget(grid_box)

        res_box = QGroupBox("3. Photo Resolution (px) & Ratio Lock")
        res_lay = QHBoxLayout(res_box)

        res_lay.addWidget(QLabel("W:"))
        self.w_slider = QSlider(Qt.Orientation.Horizontal)
        self.w_slider.setRange(MIN_PX, MAX_PX)
        self.w_slider.setValue(800)
        self.w_slider.setFixedWidth(105)

        self.w_spin = QSpinBox()
        self.w_spin.setRange(MIN_PX, MAX_PX)
        self.w_spin.setValue(800)

        self.lock_btn = QPushButton("🔓 Unlocked")
        self.lock_btn.setCheckable(True)
        self.lock_btn.setToolTip("GIMP-style aspect ratio lock between Width and Height")

        res_lay.addWidget(QLabel("H:"))
        self.h_slider = QSlider(Qt.Orientation.Horizontal)
        self.h_slider.setRange(MIN_PX, MAX_PX)
        self.h_slider.setValue(600)
        self.h_slider.setFixedWidth(105)

        self.h_spin = QSpinBox()
        self.h_spin.setRange(MIN_PX, MAX_PX)
        self.h_spin.setValue(600)

        res_lay.addWidget(self.w_slider)
        res_lay.addWidget(self.w_spin)
        res_lay.addWidget(self.lock_btn)
        res_lay.addWidget(self.h_slider)
        res_lay.addWidget(self.h_spin)
        top_bar.addWidget(res_box, stretch=1)

        export_box = QGroupBox("4. Export")
        export_lay = QHBoxLayout(export_box)
        self.btn_export = QPushButton("Export Lossless...")
        export_lay.addWidget(self.btn_export)
        top_bar.addWidget(export_box)

        root_layout.addLayout(top_bar)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        left_frame = QFrame()
        left_lay = QVBoxLayout(left_frame)
        left_lay.setContentsMargins(0, 0, 0, 0)
        left_lay.addWidget(QLabel("Photo Sequence (Drag items or use buttons):"))

        self.list_widget = QListWidget()
        self.list_widget.setDragDropMode(QListWidget.DragDropMode.InternalMove)
        self.list_widget.setDefaultDropAction(Qt.DropAction.MoveAction)
        left_lay.addWidget(self.list_widget)

        btn_row = QHBoxLayout()
        self.btn_up = QPushButton("Move Earlier")
        self.btn_down = QPushButton("Move Later")
        self.btn_remove = QPushButton("Remove")
        btn_row.addWidget(self.btn_up)
        btn_row.addWidget(self.btn_down)
        btn_row.addWidget(self.btn_remove)
        left_lay.addLayout(btn_row)

        splitter.addWidget(left_frame)

        self.canvas = CollageCanvas(self)
        splitter.addWidget(self.canvas)
        splitter.setSizes([280, 980])

        root_layout.addWidget(splitter, stretch=1)

        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)

        export_shortcut = QShortcut(QKeySequence("Ctrl+E"), self)
        export_shortcut.activated.connect(self.export_collage)

        export_action = QAction("Export Lossless Collage", self)
        export_action.triggered.connect(self.export_collage)
        self.addAction(export_action)

    def _connect_signals(self) -> None:
        self.btn_folder.clicked.connect(self.load_folder)
        self.btn_add.clicked.connect(self.add_photos)
        self.btn_clear.clicked.connect(self.clear_photos)
        self.btn_export.clicked.connect(self.export_collage)

        self.btn_up.clicked.connect(lambda: self._shift_selected(-1))
        self.btn_down.clicked.connect(lambda: self._shift_selected(1))
        self.btn_remove.clicked.connect(self._remove_selected)

        self.list_widget.currentRowChanged.connect(self._on_list_row_changed)
        self.list_widget.model().rowsMoved.connect(self._on_list_rows_moved)

        self.rows_spin.valueChanged.connect(self._on_grid_changed)
        self.cols_spin.valueChanged.connect(self._on_grid_changed)
        self.bg_combo.currentTextChanged.connect(self._on_grid_changed)

        self.lock_btn.toggled.connect(self._on_lock_toggled)
        self.w_slider.valueChanged.connect(lambda v: self._apply_width(v))
        self.w_spin.valueChanged.connect(lambda v: self._apply_width(v))
        self.h_slider.valueChanged.connect(lambda v: self._apply_height(v))
        self.h_spin.valueChanged.connect(lambda v: self._apply_height(v))

    def current_grid_params(self) -> Tuple[int, int, int, int]:
        return (
            self.rows_spin.value(),
            self.cols_spin.value(),
            self.w_spin.value(),
            self.h_spin.value(),
        )

    def set_selected_index(self, idx: Optional[int]) -> None:
        self.selected_index = idx
        self.list_widget.blockSignals(True)
        self.list_widget.setCurrentRow(-1 if idx is None else idx)
        self.list_widget.blockSignals(False)

    def _on_list_row_changed(self, row: int) -> None:
        self.selected_index = row if row >= 0 else None
        self.canvas.update()

    def _on_list_rows_moved(self, *_args) -> None:
        reordered: List[Path] = []
        for i in range(self.list_widget.count()):
            item = self.list_widget.item(i)
            p = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(p, Path):
                reordered.append(p)
        if len(reordered) == len(self.image_paths):
            self.image_paths = reordered
            self.selected_index = self.list_widget.currentRow()
            self._refresh_list_labels()
            self.canvas.update()

    def _on_lock_toggled(self, locked: bool) -> None:
        self.lock_btn.setText("🔗 Locked" if locked else "🔓 Unlocked")
        self._refresh_status()

    def _apply_width(self, new_w: int) -> None:
        if self._syncing_ratio:
            return
        old_w = self.w_spin.value()
        old_h = self.h_spin.value()
        self._syncing_ratio = True
        try:
            self.w_slider.setValue(new_w)
            self.w_spin.setValue(new_w)
            if self.lock_btn.isChecked() and old_w > 0:
                new_h = max(MIN_PX, min(MAX_PX, int(round(old_h * (new_w / old_w)))))
                self.h_slider.setValue(new_h)
                self.h_spin.setValue(new_h)
        finally:
            self._syncing_ratio = False
        self.canvas.clear_cache()
        self._refresh_ui()

    def _apply_height(self, new_h: int) -> None:
        if self._syncing_ratio:
            return
        old_w = self.w_spin.value()
        old_h = self.h_spin.value()
        self._syncing_ratio = True
        try:
            self.h_slider.setValue(new_h)
            self.h_spin.setValue(new_h)
            if self.lock_btn.isChecked() and old_h > 0:
                new_w = max(MIN_PX, min(MAX_PX, int(round(old_w * (new_h / old_h)))))
                self.w_slider.setValue(new_w)
                self.w_spin.setValue(new_w)
        finally:
            self._syncing_ratio = False
        self.canvas.clear_cache()
        self._refresh_ui()

    def _on_grid_changed(self, *_args) -> None:
        self.canvas.clear_cache()
        self._refresh_ui()

    def ingest_paths(self, raw_paths: List[Path], insert_at: Optional[int] = None) -> None:
        collected: List[Path] = []
        for item in raw_paths:
            if item.is_dir():
                dir_files = sorted(
                    (p for p in item.iterdir() if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS),
                    key=lambda p: p.name.lower(),
                )
                collected.extend(dir_files)
            elif item.is_file() and item.suffix.lower() in SUPPORTED_EXTENSIONS:
                collected.append(item)

        if not collected:
            QMessageBox.warning(
                self,
                "No Supported Photos",
                "No supported image files (.jpg, .jpeg, .png, .webp, .bmp, .tif, .tiff) were found.",
            )
            return

        if insert_at is not None and 0 <= insert_at <= len(self.image_paths):
            self.image_paths[insert_at:insert_at] = collected
            self.selected_index = insert_at
        else:
            start_idx = len(self.image_paths)
            self.image_paths.extend(collected)
            if self.selected_index is None:
                self.selected_index = start_idx

        self._refresh_ui()

    def load_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Select Photo Folder")
        if not folder:
            return
        src = Path(folder)
        files = sorted(
            (p for p in src.iterdir() if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS),
            key=lambda p: p.name.lower(),
        )
        if not files:
            QMessageBox.warning(self, "Empty Folder", "No supported image files found in that folder.")
            return
        self.image_paths = files
        self.selected_index = 0
        self.canvas.clear_cache()
        self._refresh_ui()

    def add_photos(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Select Single or Multiple Photos",
            "",
            "Images (*.jpg *.jpeg *.png *.webp *.bmp *.tif *.tiff);;All Files (*.*)",
        )
        if not files:
            return
        sorted_files = sorted((Path(f) for f in files), key=lambda p: p.name.lower())
        self.ingest_paths(sorted_files)

    def clear_photos(self) -> None:
        self.image_paths.clear()
        self.selected_index = None
        self.canvas.clear_cache()
        self._refresh_ui()

    def reorder_photos(self, src_idx: int, dst_idx: int) -> None:
        if not (0 <= src_idx < len(self.image_paths)):
            return
        if dst_idx < len(self.image_paths):
            self.image_paths[src_idx], self.image_paths[dst_idx] = (
                self.image_paths[dst_idx],
                self.image_paths[src_idx],
            )
            self.selected_index = dst_idx
        else:
            moved = self.image_paths.pop(src_idx)
            self.image_paths.append(moved)
            self.selected_index = len(self.image_paths) - 1
        self._refresh_ui()

    def _shift_selected(self, delta: int) -> None:
        if self.selected_index is None:
            return
        target = self.selected_index + delta
        if 0 <= target < len(self.image_paths):
            self.reorder_photos(self.selected_index, target)

    def _remove_selected(self) -> None:
        if self.selected_index is None or not (0 <= self.selected_index < len(self.image_paths)):
            return
        del self.image_paths[self.selected_index]
        if not self.image_paths:
            self.selected_index = None
        else:
            self.selected_index = min(self.selected_index, len(self.image_paths) - 1)
        self._refresh_ui()

    def _refresh_list_labels(self) -> None:
        rows, cols, _w, _h = self.current_grid_params()
        max_slots = rows * cols
        self.list_widget.blockSignals(True)
        for idx, path in enumerate(self.image_paths):
            if idx < max_slots:
                r, c = divmod(idx, cols)
                tag = f"[R{r + 1}:C{c + 1}]"
            else:
                tag = "[Overflow]"
            item = self.list_widget.item(idx)
            if item is not None:
                item.setText(f"{idx + 1}. {tag} {path.name}")
                item.setData(Qt.ItemDataRole.UserRole, path)
        self.list_widget.blockSignals(False)

    def _refresh_ui(self) -> None:
        rows, cols, _w, _h = self.current_grid_params()
        max_slots = rows * cols

        self.list_widget.blockSignals(True)
        self.list_widget.clear()
        for idx, path in enumerate(self.image_paths):
            if idx < max_slots:
                r, c = divmod(idx, cols)
                tag = f"[R{r + 1}:C{c + 1}]"
            else:
                tag = "[Overflow]"
            item = QListWidgetItem(f"{idx + 1}. {tag} {path.name}")
            item.setData(Qt.ItemDataRole.UserRole, path)
            self.list_widget.addItem(item)

        if self.selected_index is not None and 0 <= self.selected_index < len(self.image_paths):
            self.list_widget.setCurrentRow(self.selected_index)
        self.list_widget.blockSignals(False)

        self._refresh_status()
        self.canvas.update()

    def _refresh_status(self) -> None:
        rows, cols, cell_w, cell_h = self.current_grid_params()
        max_slots = rows * cols
        placed = min(len(self.image_paths), max_slots)
        empty = max_slots - placed
        overflow = max(0, len(self.image_paths) - max_slots)
        ratio_txt = "Locked" if self.lock_btn.isChecked() else "Unlocked"

        msg = (
            f"Grid: {rows}×{cols} ({max_slots} slots) | Photo: {cell_w}×{cell_h} px ({ratio_txt}) | "
            f"Canvas: {cols * cell_w}×{rows * cell_h} px | Placed: {placed} | Empty: {empty}"
        )
        if overflow:
            msg += f" | Overflow: {overflow}"
        self.status_bar.showMessage(msg)

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            paths = [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()]
            self.ingest_paths(paths)
            event.acceptProposedAction()
        else:
            event.ignore()

    def export_collage(self) -> None:
        if not self.image_paths:
            QMessageBox.warning(self, "No Photos", "Add or drop at least one photo before exporting.")
            return

        rows, cols, cell_w, cell_h = self.current_grid_params()
        out_path_str, _ = QFileDialog.getSaveFileName(
            self,
            "Export Lossless Collage",
            str(Path.home() / "Desktop" / "collage_out.png"),
            "Lossless PNG (*.png);;Uncompressed TIFF (*.tiff *.tif)",
        )
        if not out_path_str:
            return

        out_file = Path(out_path_str)
        is_white = self.bg_combo.currentText() == "White"
        bg_rgba = (255, 255, 255, 255) if is_white else (0, 0, 0, 0)

        canvas_w = cols * cell_w
        canvas_h = rows * cell_h
        max_slots = rows * cols
        selected_files = self.image_paths[:max_slots]

        try:
            self.status_bar.showMessage("Rendering lossless collage...")
            QApplication.processEvents()

            collage = Image.new("RGBA", (canvas_w, canvas_h), bg_rgba)
            for idx, img_path in enumerate(selected_files):
                r, c = divmod(idx, cols)
                x = c * cell_w
                y = r * cell_h
                with Image.open(img_path) as raw:
                    oriented = ImageOps.exif_transpose(raw).convert("RGBA")
                    resized = oriented.resize((cell_w, cell_h), resample=Image.Resampling.LANCZOS)
                    collage.paste(resized, (x, y), resized)

            ext = out_file.suffix.lower()
            if ext in {".tif", ".tiff"}:
                collage.save(out_file, format="TIFF", compression=None)
            else:
                if ext != ".png":
                    out_file = out_file.with_suffix(".png")
                collage.save(out_file, format="PNG", compress_level=0)

            self._refresh_status()
            QMessageBox.information(
                self,
                "Export Complete",
                f"Saved {canvas_w}×{canvas_h} px lossless collage to:\n{out_file}",
            )
        except Exception as exc:
            self._refresh_status()
            QMessageBox.critical(self, "Export Error", f"Failed to export collage:\n{exc}")


def main() -> None:
    app = QApplication(sys.argv)
    window = WindowsCollageApp()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
