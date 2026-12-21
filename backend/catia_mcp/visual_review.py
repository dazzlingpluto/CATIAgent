"""Local CATIA view capture. Silhouette measurements are advisory, never a CAD tolerance."""
from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import numpy as np
from PySide6.QtGui import QImage
from pycatia.in_interfaces.viewpoint_3d import ViewPoint3D


def _capture(viewer: Any, path: Path) -> QImage:
    # The V5 code for 5 is JPEG. Ask for a lossless bitmap, then store real PNGs.
    with TemporaryDirectory(dir=path.parent) as folder:
        bitmap = Path(folder) / "viewport.bmp"
        viewer.Update()
        viewer.CaptureToFile(4, str(bitmap))
        image = QImage(str(bitmap))
        if image.isNull() or not image.save(str(path), "PNG"):
            raise OSError("CATIA 视口图像为空或无法保存")
    return image


def _enclosed_areas(mask: np.ndarray) -> list[int]:
    """Run-length connected components. Ignore the background connected to the frame."""
    h, w = mask.shape
    previous = []
    parent, sizes = [0], [0]

    def root(k: int) -> int:
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    for y, row in enumerate(mask):
        current = []
        index = 0
        changes = np.flatnonzero(np.diff(row, prepend=False, append=False))
        for left, right in changes.reshape(-1, 2):
            label = 0 if y in (0, h-1) or left == 0 or right == w else len(parent)
            if label:
                parent.append(label)
                sizes.append(0)
            while index < len(previous) and previous[index][1] <= left:
                index += 1
            j = index
            while j < len(previous) and previous[j][0] < right:
                other = root(previous[j][2])
                if other != label:
                    label, old = sorted((other, label))
                    parent[old] = label
                    sizes[label] += sizes[old]
                j += 1
            sizes[label] += int(right - left)
            current.append((left, right, label))
        previous = current
    return sorted((size for i, size in enumerate(sizes) if i and parent[i] == i), reverse=True)


def visible_openings(image: QImage) -> int | None:
    """Count large background islands in an orthographic view, not blind or side holes."""
    rgba = image.convertToFormat(QImage.Format.Format_RGBA8888)
    h, w = rgba.height(), rgba.width()
    if min(h, w) < 160:
        return None
    data = np.frombuffer(rgba.constBits(), np.uint8).reshape(h, w, 4)
    # Limit resolution and omit compass and axis widgets near the corners.
    stride = max(1, min(h, w) // 720)
    img = data[h//12:-h//12:stride, w//12:-w//12:stride, :3].astype(np.int16)
    bg = np.median(img[:5], axis=(0, 1))
    mask = np.max(np.abs(img - bg), axis=2) < 12
    if not 0.05 < mask.mean() < 0.99:
        return None
    # Suppress hairline origin marks that could split one visible opening.
    filled = np.logical_or.reduce([np.roll(mask, shift, (0, 1)) for shift in
                                   ((0, 0), (0, 1), (0, -1), (1, 0), (-1, 0))])
    return sum(area >= max(30, mask.size * 0.00008) for area in _enclosed_areas(filled))


def capture_solid_views(app: Any, doc: Any, out_path: Path) -> dict[str, Any]:
    """Capture an isometric and a plan view in the new part window, restoring its view."""
    doc.activate()
    window = app.com_object.ActiveWindow
    viewer = window.ActiveViewer
    vp = ViewPoint3D(viewer.Viewpoint3D)
    original = (window.WindowState, window.Layout, viewer.RenderingMode, vp.projection_mode,
                vp.get_origin(), vp.get_sight_direction(), vp.get_up_direction(), vp.zoom)
    top = out_path.with_suffix(".top.png")
    try:
        window.WindowState = 0
        window.Layout = 1
        viewer.RenderingMode = 1
        vp.projection_mode = 1
        for path, sight, up in (
            (out_path, (-0.40557979, 0.40557979, -0.81915204), (-0.57922797, 0.57922797, 0.57357644)),
            (top, (0., 0., -1.), (0., 1., 0.)),
        ):
            vp.put_sight_direction(sight)
            vp.put_up_direction(up)
            viewer.Viewpoint3D = vp.com_object
            viewer.Reframe()
            frame = _capture(viewer, path)
        count = visible_openings(frame)
        message = "可切换俯视图核对外形与孔位。"
        if count is not None:
            message = f"俯视图估计有 {count} 个可见开口，侧孔及盲孔需另行核对。"
        return {"top_path": str(top), "visible_openings": count, "message": message}
    finally:
        state, layout, mode, projection, origin, sight, up, zoom = original
        try:
            vp.projection_mode = projection
            vp.put_sight_direction(sight)
            vp.put_up_direction(up)
            vp.put_origin(origin)
            if projection == 1:
                vp.zoom = zoom
            viewer.Viewpoint3D = vp.com_object
        finally:
            viewer.RenderingMode = mode
            window.Layout = layout
            window.WindowState = state
            viewer.Update()
