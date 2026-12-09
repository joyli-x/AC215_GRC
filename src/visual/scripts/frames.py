"""Takes incoming video frames and samples to a target frame rate."""

import math
import os

import cv2

# A timestamp this far behind the previous frame means the file's clock started over (e.g. joined
# recordings): the timeline continues from there instead of every later frame counting as "early".
RESTART_MS = 1000
# Longest video analysed, in whole seconds like the page's check (src/frontend/logic.js): reading
# stops at the first frame at MAX_MEDIA_S + 1 s, so a video whose length the browser could not read
# cannot run into the 900 s request timeouts. Audio has the same limit.
MAX_MEDIA_S = int(os.environ.get("MAX_MEDIA_S", "600"))
# Most frames read per second of MAX_MEDIA_S: 240 fps is far above any webcam or phone.
MAX_FPS = 240


class VideoTooLong(ValueError):
    """The timeline passed MAX_MEDIA_S, or the file holds more frames than MAX_FPS allows in that
    time: refused (api.py answers 422 video_too_long)."""

    def __init__(self, limit_s, why=None):
        super().__init__(why or f"video runs past {limit_s} s")
        self.limit_s = limit_s
        self.stage = None          # set by pipeline.cached: the stage that was reading


def iter_frames(path, target_fps=10):
    """Yield (t_ms, rgb) about target_fps times per second of video.

    t_ms is each frame's own timestamp in the file (CAP_PROP_POS_MSEC), not frame_index / fps
    (templates/README.md section 2): browser webm often has a variable frame rate (a webcam drops
    to ~15 fps in dim light while the file still says 30), and index-based times squeeze the
    timeline. Frames are also picked by time, one per 1/target_fps slot, so slow stretches are
    sampled as densely as fast ones.

    t_ms strictly increases (MediaPipe detect_for_video rejects anything else), and the output is
    the same on every run (video_quality decodes the file a second time and checks it).
    Raises VideoTooLong at the first frame whose time is MAX_MEDIA_S + 1 s or later, or once more
    than (MAX_MEDIA_S + 1) * MAX_FPS frames were grabbed.
    """
    cap = cv2.VideoCapture(str(path))

    native_fps = cap.get(cv2.CAP_PROP_FPS)
    if not native_fps > 0:
        native_fps = 30.0
    ms_per_frame = 1000.0 / native_fps
    step_ms = 1000.0 / target_fps
    # a frame up to half a frame early still counts for its slot, so constant-rate video
    # keeps the old picks (every 3rd frame of a 30 fps clip at 0, 100, 200 ms ...)
    slack = min(ms_per_frame, step_ms) / 2

    limit_ms = (MAX_MEDIA_S + 1) * 1000
    # the timeline alone does not bound the work: a crafted 100,000 fps file fits millions of tiny
    # frames under limit_ms, and grab() decodes every one of them
    max_grabs = (MAX_MEDIA_S + 1) * MAX_FPS
    next_due, last_t, offset, prev_t = 0.0, -1, 0.0, None
    grabbed = 0
    try:
        while cap.grab():
            grabbed += 1
            if grabbed > max_grabs:
                raise VideoTooLong(MAX_MEDIA_S, f"video has more than {max_grabs} frames")
            t = cap.get(cv2.CAP_PROP_POS_MSEC)
            if t > 0:
                t += offset
                # only a time from the decoder can mean the clock started over
                if prev_t is not None and t < prev_t - RESTART_MS:
                    offset += prev_t + ms_per_frame - t
                    t = prev_t + ms_per_frame
            else:
                # no timestamp from the backend: one frame after the previous one. Not index / fps,
                # which in a variable-frame-rate file lands seconds early and would look like a restart.
                t = 0.0 if prev_t is None else prev_t + ms_per_frame
            prev_t = t
            if t >= limit_ms:
                raise VideoTooLong(MAX_MEDIA_S)
            if t < next_due - slack:
                continue
            ret, frame = cap.retrieve()
            if not ret:
                continue
            # the first slot after this frame, computed rather than stepped to: a file whose clock
            # jumps by hours must not spin through every empty slot in between
            next_due = (math.floor((t + slack) / step_ms) + 1) * step_ms
            last_t = max(int(round(t)), last_t + 1)
            yield last_t, cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
    finally:
        cap.release()
