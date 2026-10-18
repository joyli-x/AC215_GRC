"""Uses Google FaceLandmarker to mark incoming video. Requires timestamps in ms and RGB color."""

import mediapipe as mp
from mediapipe.tasks import python
from mediapipe.tasks.python import vision
from .frames import iter_frames
import pandas as pd
import numpy as np

# Consideration: What if you have a lazy eye?
def run(path, model_path="face_landmarker.task", fps=10):
    
    opts = vision.FaceLandmarkerOptions(
        base_options= python.BaseOptions(model_asset_path=model_path),
        running_mode= vision.RunningMode.VIDEO,
        num_faces=1,
        output_face_blendshapes=True,
        output_facial_transformation_matrixes=True,)

    rows = []
    with vision.FaceLandmarker.create_from_options(opts) as lm:
        for timestamp, rgb_frame in iter_frames(path, fps):
            img = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb_frame)
            res = lm.detect_for_video(img, timestamp)  # t_ms must increase
            if res.face_landmarks:
                pts = np.array([[p.x, p.y, p.z] for p in res.face_landmarks[0]])
                bs = {b.category_name: b.score for b in res.face_blendshapes[0]}
                M = res.facial_transformation_matrixes[0]
                rows.append(dict(t_ms=timestamp, detected=True, landmarks=pts, blendshapes=bs, matrix=M))
            else:
                rows.append(dict(t_ms=timestamp, detected=False, landmarks=None, blendshapes=None, matrix=None))
    return pd.DataFrame(rows)

# TODO: Can we track hand gestures too?
def gestures(path, model_path="face_landmarker.task", fps=10):
    return None