"""A localized comparison of a STEP and a kernel-checked repair during Made import."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QVBoxLayout

from .theme import MUTE


class ImportRepairDialog(QDialog):
    def __init__(self, candidate, images, parent=None):
        super().__init__(parent)
        self.setWindowTitle("STEP manufacturability option")
        layout = QVBoxLayout(self)

        def label(text, *, muted=False):
            widget = QLabel(text)
            widget.setTextFormat(Qt.TextFormat.PlainText)
            widget.setWordWrap(True)
            if muted:
                widget.setStyleSheet(f"color: {MUTE}")
            return widget

        layout.addWidget(label(candidate["name"], muted=True))
        title = label(candidate["what"])
        font = title.font()
        font.setBold(True)
        font.setPointSize(font.pointSize() + 2)
        title.setFont(font)
        layout.addWidget(title)
        layout.addWidget(label(candidate["why"]))

        row = QHBoxLayout()
        for key, caption in (("before", "Imported geometry"), ("after", "Suggested geometry")):
            column = QVBoxLayout()
            picture = QLabel()
            image = QPixmap()
            image.loadFromData(images[key], "PNG")
            picture.setPixmap(image.scaled(320, 214, Qt.AspectRatioMode.KeepAspectRatio,
                                           Qt.TransformationMode.SmoothTransformation))
            picture.setAccessibleName(caption)
            column.addWidget(picture)
            column.addWidget(label(caption, muted=True))
            row.addLayout(column)
        layout.addLayout(row)
        layout.addWidget(label("Green highlights show added material, even behind a surface.", muted=True))
        layout.addWidget(label(f"Adds {candidate['added_volume']:.3g} mm³ ({candidate['added_percent']:.3g}%) without changing "
                               "the part’s overall dimensions. Check clearance near the corners."))
        if remaining := candidate["remaining"]:
            layout.addWidget(label("Still fails after this change\n" + "\n".join(remaining)))
        layout.addWidget(label("This choice only stages the repair for import review. It does not apply the task.", muted=True))

        buttons = QDialogButtonBox()
        self.skip = buttons.addButton("Skip this fix", QDialogButtonBox.ButtonRole.RejectRole)
        self.stage = buttons.addButton("Stage suggested fix", QDialogButtonBox.ButtonRole.AcceptRole)
        self.stage.setAutoDefault(False)
        self.skip.setDefault(True)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)
