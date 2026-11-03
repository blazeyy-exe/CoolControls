"""Validated, versioned user preferences for Airspace's desktop runtime."""

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional


@dataclass(frozen=True)
class AirspaceConfig:
    schema_version: int = 1
    camera_index: int = 0
    camera_width: Optional[int] = None
    camera_height: Optional[int] = None
    tracking_confidence: float = 0.5
    pointer_smoothing_alpha: float = 0.45
    preferred_interaction_mode: str = "legacy_mouse"
    calibration_profile: str = "spatial_calibration.json"

    def __post_init__(self):
        if isinstance(self.schema_version, bool) or self.schema_version != 1:
            raise ValueError("unsupported Airspace config schema")
        if isinstance(self.camera_index, bool) or not isinstance(self.camera_index, int):
            raise ValueError("camera_index must be an integer")
        if not 0 <= self.camera_index <= 15:
            raise ValueError("camera_index must be between 0 and 15")
        if (self.camera_width is None) != (self.camera_height is None):
            raise ValueError("camera_width and camera_height must be set together")
        if self.camera_width is not None:
            if (isinstance(self.camera_width, bool) or isinstance(self.camera_height, bool)
                    or not isinstance(self.camera_width, int)
                    or not isinstance(self.camera_height, int)
                    or not 320 <= self.camera_width <= 7680
                    or not 240 <= self.camera_height <= 4320):
                raise ValueError("camera resolution is outside supported bounds")
        if (isinstance(self.tracking_confidence, bool)
                or not isinstance(self.tracking_confidence, (int, float))
                or not 0.1 <= self.tracking_confidence <= 0.99):
            raise ValueError("tracking_confidence must be between 0.1 and 0.99")
        if (isinstance(self.pointer_smoothing_alpha, bool)
                or not isinstance(self.pointer_smoothing_alpha, (int, float))
                or not 0.05 <= self.pointer_smoothing_alpha <= 1.0):
            raise ValueError("pointer_smoothing_alpha must be between 0.05 and 1.0")
        if self.preferred_interaction_mode not in (
                "legacy_mouse", "air_pointer", "presenter_mode"):
            raise ValueError("unsupported preferred_interaction_mode")
        if not isinstance(self.calibration_profile, str) or not self.calibration_profile:
            raise ValueError("calibration_profile must be a file name in the project folder")
        profile = Path(self.calibration_profile)
        if (profile.is_absolute() or len(profile.parts) != 1
                or profile.name in (".", "..")):
            raise ValueError("calibration_profile must be a file name in the project folder")

    @classmethod
    def from_mapping(cls, data):
        if not isinstance(data, dict):
            raise ValueError("Airspace config must be a JSON object")
        allowed = set(cls.__dataclass_fields__)
        unexpected = set(data) - allowed
        if unexpected:
            raise ValueError("unknown Airspace config fields: {}".format(
                ", ".join(sorted(unexpected))))
        try:
            return cls(**data)
        except TypeError as error:
            raise ValueError("invalid Airspace config: {}".format(error)) from error

    @classmethod
    def load(cls, path):
        path = Path(path)
        if not path.exists():
            return cls()
        try:
            return cls.from_mapping(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError) as error:
            raise ValueError("could not load Airspace config: {}".format(error)) from error

    def save(self, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(json.dumps(asdict(self), indent=2) + "\n", encoding="utf-8")
        temporary.replace(path)

    def public_dict(self):
        """Return only the preference values allowed through the UI contract."""
        return {
            "camera_index": self.camera_index,
            "camera_width": self.camera_width,
            "camera_height": self.camera_height,
            "tracking_confidence": self.tracking_confidence,
            "pointer_smoothing_alpha": self.pointer_smoothing_alpha,
            "preferred_interaction_mode": self.preferred_interaction_mode,
            "calibration_profile": self.calibration_profile,
        }
