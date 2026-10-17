"""
Defaults for others. Each stage reads settings with get(cfg, key): if your Config
dataclass has the field it wins, otherwise the default below is used. So you can start
without touching config.py and promote a value into it when you want to tune it.
"""

DEFAULTS = dict(
    # already in your Config (kept here as fallbacks)
    fps=10,
    window_s=2.0,
    min_face_frac=0.5,       # window is face_visible if >= this fraction of frames are usable

    # frame usability
    frame_aspect=16 / 9,     # width / height; pipeline passes the real value from the video
    min_face_w=0.06,         # face bbox narrower than this fraction of frame width -> unusable
    max_out_frac=0.10,       # more than this fraction of landmarks outside the frame -> unusable
    ear_min=0.12,            # eye-openness below this = blink; gaze skipped for that frame

    # gaze
    eye_gain=1.25,           # iris offset (fraction of half eye width) -> eyeball angle; approximate
    gaze_yaw_deg=12.0,       # |horizontal gaze error| below this counts as "on camera"
    gaze_pitch_deg=15.0,     # |vertical gaze error| below this counts as "on camera"
    camera_hfov_deg=60.0,    # webcam horizontal field of view (typical 60-78)

    # windows / expression
    expr_scale=0.10,         # blendshape std of this size maps to expression_variation = 1.0
    min_expr_frames=3,
    min_gaze_frames=3,

    # quality flags
    flag_frac=0.5,           # window gets a lighting flag if >= this fraction of its face frames have it
    video_flag_frac=0.25,    # top-level flag if >= this fraction of windows have it
)


def get(cfg, key):
    return getattr(cfg, key, DEFAULTS[key])
