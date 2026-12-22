"""Pictures for the map: read from a file, a drop or the clipboard, kept in the
history as base64, and turned back into pixmaps.

Intent (prompt, 2026-12-22): images are added from a file on disk, by drag and
drop, or by pasting a screenshot from the clipboard. They live in the history
file itself, so it still holds everything. PNG and JPEG files are kept as they
are; anything else (and pasted screenshots) becomes PNG. Pictures larger than
MAX_SIDE_px are scaled down, so a screenshot does not bloat the history.
"""

import base64
from pathlib import Path

from PyQt5.QtCore import QBuffer, QByteArray, QIODevice, Qt
from PyQt5.QtGui import QImage, QImageReader, QPixmap

MAX_SIDE_px = 2048
KEPT_FORMATS = ("png", "jpeg")


def encode(data, name):
    """(name, base64 text, format) of a picture given as file bytes."""
    buffer = QBuffer()
    buffer.setData(QByteArray(data))
    buffer.open(QIODevice.ReadOnly)
    reader = QImageReader(buffer)
    file_format = bytes(reader.format()).decode()
    image = reader.read()
    if image.isNull():
        raise ValueError(f"{name}: not a picture ({reader.errorString()})")
    if file_format in KEPT_FORMATS and max(image.width(), image.height()) <= MAX_SIDE_px:
        return name, base64.b64encode(data).decode("ascii"), file_format
    return encode_image(image, name)


def encode_image(image, name):
    """(name, base64 text, "png") of a QImage, scaled down if it is large."""
    if max(image.width(), image.height()) > MAX_SIDE_px:
        image = image.scaled(MAX_SIDE_px, MAX_SIDE_px, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    buffer = QBuffer()
    buffer.open(QIODevice.WriteOnly)
    image.save(buffer, "PNG")
    return name, base64.b64encode(bytes(buffer.data())).decode("ascii"), "png"


def from_file(path):
    path = Path(path)
    return encode(path.read_bytes(), path.name)


def from_mime(mime):
    """A picture from a drop or the clipboard: a picture file, or the picture
    itself (a screenshot). None if there is none."""
    for url in mime.urls() if mime.hasUrls() else []:
        if url.isLocalFile():
            try:
                return from_file(url.toLocalFile())
            except (OSError, ValueError):
                continue
    if mime.hasImage():
        image = QImage(mime.imageData())
        if not image.isNull():
            return encode_image(image, "pasted image")
    return None


_pixmaps = {}  # base64 text -> QPixmap; the text is in the history anyway


def pixmap(text):
    """The picture of an image event, decoded once."""
    if text not in _pixmaps:
        image = QImage.fromData(base64.b64decode(text))
        _pixmaps[text] = QPixmap.fromImage(image)
    return _pixmaps[text]
