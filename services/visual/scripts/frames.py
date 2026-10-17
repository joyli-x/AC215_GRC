"""Takes incoming video frames and samples to a target frame rate."""

import cv2

def iter_frames(path, target_fps=10):
    cap = cv2.VideoCapture(path)
    
    native_fps = cap.get(cv2.CAP_PROP_FPS)
    if native_fps <= 0:
        native_fps = 30.0

    #how many frames to advance per step
    frame_step = max(1, int(round(native_fps / target_fps)))
    ms_per_frame = 1000.0 / native_fps

    frame_idx = 0
    while True:
        ret, frame = cap.read()
        if not ret:
            break

        t_ms = int(frame_idx * ms_per_frame)
        yield t_ms, cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)   

        for _ in range(frame_step - 1):
            if not cap.grab():
                break
            frame_idx += 1
        frame_idx += 1 

    cap.release()


