#!/usr/bin/env python

from dataclasses import dataclass, asdict
from pathlib import Path

@dataclass(frozen=True)
class Config:
    fps: int = 10
    window_s: float = 2.0
    model_path: str = "models/face_landmarker.task"
    out_root: Path = Path("out")
    min_face_frac: float = 0.5

cfg = Config()

