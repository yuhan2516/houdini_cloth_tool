# -*- coding: utf-8 -*-
"""Preview/playblast profile helpers for v2.

The goal is not to claim Houdini flipbook can be pixel-identical to Maya
Viewport 2.0 by default.  Instead, a profile records the camera, display, color
and capture assumptions that must be aligned before comparing preview output.
"""


class PreviewProfile(object):
    """Serializable preview profile used by Maya-match preview tools."""

    def __init__(self, name="Maya Match", camera=None, display=None, color=None,
                 capture=None):
        self.name = name or "Maya Match"
        self.camera = dict(camera or {})
        self.display = dict(display or {})
        self.color = dict(color or {})
        self.capture = dict(capture or {})

    def to_dict(self):
        return {
            "name": self.name,
            "camera": dict(self.camera),
            "display": dict(self.display),
            "color": dict(self.color),
            "capture": dict(self.capture),
        }

    @classmethod
    def from_dict(cls, data):
        data = data or {}
        return cls(
            name=data.get("name", "Maya Match"),
            camera=data.get("camera", {}),
            display=data.get("display", {}),
            color=data.get("color", {}),
            capture=data.get("capture", {}),
        )


def default_maya_match_profile():
    """Return conservative defaults for matching a Maya playblast workflow."""
    return PreviewProfile(
        name="Maya Viewport 2.0 Match",
        camera={
            "camera_path": "",
            "resolution_x": 1920,
            "resolution_y": 1080,
            "pixel_aspect": 1.0,
            "near_clip": None,
            "far_clip": None,
        },
        display={
            "viewport_renderer": "OpenGL",
            "display_lights": "scene",
            "shadows": False,
            "ambient_occlusion": False,
            "anti_alias": True,
            "wireframe_on_shaded": False,
            "background": "default",
        },
        color={
            "ocio_config": "",
            "view_transform": "",
            "look": "",
            "exposure": 0.0,
            "gamma": 1.0,
        },
        capture={
            "frame_start": None,
            "frame_end": None,
            "frame_step": 1,
            "output_dir": "$HIP/preview",
            "file_pattern": "$HIP/preview/$OS.$F4.jpg",
        },
    )


def profile_warnings(profile):
    """Return human-readable warnings for incomplete match-critical fields."""
    profile = profile if isinstance(profile, PreviewProfile) else PreviewProfile.from_dict(profile)
    warnings = []
    camera = profile.camera
    capture = profile.capture
    if not camera.get("camera_path"):
        warnings.append("Camera path is empty.")
    if not camera.get("resolution_x") or not camera.get("resolution_y"):
        warnings.append("Resolution is incomplete.")
    if capture.get("frame_start") is None or capture.get("frame_end") is None:
        warnings.append("Frame range is incomplete.")
    color = profile.color
    if not color.get("ocio_config") and not color.get("view_transform"):
        warnings.append("Color management is not specified.")
    return warnings

