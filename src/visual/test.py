"""
Sanity check for frames.py and landmarks.py on a short test video.

Usage:
    python test_v0_v1.py my_clip.mp4
    python test_v0_v1.py my_clip.mp4 --fps 10 --model face_landmarker.task --out debug_out

Use a SHORT clip (5-20 s). v1 processes the whole video.

Writes to <out>/:
    frame_first.jpg, frame_mid.jpg, frame_last.jpg   raw decoded frames (check orientation!)
    overlay_*.jpg                                     landmarks drawn on detected frames
    contact_sheet.jpg                                 all overlays in one grid
"""
import argparse
import sys
from pathlib import Path

import cv2
import numpy as np

from scripts.frames import iter_frames
import scripts.landmarks as landmarks

IRIS = range(468, 478)  # iris landmarks (468-472 one eye, 473-477 the other)

results = []  # (label, ok, detail)


def check(label, ok, detail=""):
    results.append((label, bool(ok), detail))
    print(f"  [{'PASS' if ok else 'FAIL'}] {label}" + (f"  ({detail})" if detail else ""))


def save_rgb(path, rgb):
    cv2.imwrite(str(path), cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))


# ----------------------------------------------------------------- v0
def test_v0(video, fps, out):
    print("\n=== v0: frame decoding ===")
    cap = cv2.VideoCapture(video)
    check("video opens", cap.isOpened())
    if not cap.isOpened():
        return None
    native_fps = cap.get(cv2.CAP_PROP_FPS)
    n_native = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    cap.release()
    print(f"  native fps={native_fps:.2f}, native frames={n_native}, "
          f"duration~{n_native / native_fps:.1f}s" if native_fps else "  native fps unknown")

    ts, _first, _mid, _last = [], None, None, None
    frames_cache = []
    for t_ms, rgb in iter_frames(video, fps):
        ts.append(t_ms)
        frames_cache.append(rgb.shape)
    n = len(ts)
    check("frames decoded", n > 0, f"{n} frames")
    if n == 0:
        return None

    ts_arr = np.array(ts, dtype=float)
    d = np.diff(ts_arr)
    check("timestamps strictly increasing", bool(np.all(d > 0)),
          f"{int(np.sum(d <= 0))} non-increasing steps")
    if len(d):
        expected = 1000.0 / fps
        med = float(np.median(d))
        check("median spacing matches target fps", abs(med - expected) / expected < 0.25,
              f"median {med:.1f} ms vs expected {expected:.1f} ms")
        gaps = d[d > 2.5 * expected]
        check("no large timestamp gaps", len(gaps) == 0,
              f"{len(gaps)} gaps > {2.5 * expected:.0f} ms" if len(gaps) else "")
    check("consistent frame shape", len(set(frames_cache)) == 1, str(frames_cache[0]))

    # save first / mid / last frames so you can eyeball orientation
    want = {0: "first", n // 2: "mid", n - 1: "last"}
    for i, (t_ms, rgb) in enumerate(iter_frames(video, fps)):
        if i in want:
            save_rgb(out / f"frame_{want[i]}.jpg", rgb)
        if i >= n - 1:
            break
    print(f"  saved frame_first/mid/last.jpg to {out}/  <- open one and confirm the face is UPRIGHT")
    return ts_arr


# ----------------------------------------------------------------- v1
def test_v1(video, fps, model, out, n_ts):
    print("\n=== v1: landmarks ===")
    df = landmarks.run(video, model, fps)
    check("one row per frame", len(df) == n_ts, f"{len(df)} rows vs {n_ts} frames")

    det = df["detected"].astype(bool)
    rate = det.mean() if len(df) else 0
    check("face detected in some frames", det.any(), f"{det.sum()}/{len(df)} = {rate:.0%}")
    if not det.any():
        return df

    sub = df[det]
    lm_counts = {len(x) for x in sub["landmarks"]}
    check("478 landmarks per detected frame (468 + 10 iris)", lm_counts == {478}, str(lm_counts))

    bs_counts = {len(x) for x in sub["blendshapes"]}
    check("52 blendshapes per detected frame", bs_counts == {52}, str(bs_counts))

    shapes = {np.asarray(m).shape for m in sub["matrix"]}
    check("transformation matrix is 4x4", shapes == {(4, 4)}, str(shapes))

    all_pts = np.stack(sub["landmarks"].to_list())
    in_range = np.mean((all_pts[..., :2] >= -0.05) & (all_pts[..., :2] <= 1.05))
    check("x,y landmarks are normalized (~0-1)", in_range > 0.98, f"{in_range:.1%} in range")

    # detection dropouts: longest run of missed frames
    miss = (~det).to_numpy().astype(int)
    longest = run = 0
    for v in miss:
        run = run + 1 if v else 0
        longest = max(longest, run)
    print(f"  info: longest run of missed frames = {longest}")

    # ---- overlays
    detected_idx = np.flatnonzero(det.to_numpy())
    picks = set(np.linspace(0, len(detected_idx) - 1, min(6, len(detected_idx)), dtype=int))
    pick_rows = {int(detected_idx[i]) for i in picks}

    tiles = []
    for i, (t_ms, rgb) in enumerate(iter_frames(video, fps)):
        if i not in pick_rows:
            continue
        row = df.iloc[i]
        img = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        h, w = img.shape[:2]
        pts = np.asarray(row["landmarks"])
        for j, (x, y, _) in enumerate(pts):
            c = (0, 0, 255) if j in IRIS else (0, 255, 0)
            r = 2 if j in IRIS else 1
            cv2.circle(img, (int(x * w), int(y * h)), r, c, -1)
        jaw = row["blendshapes"].get("jawOpen", float("nan"))
        cv2.putText(img, f"t={int(t_ms)}ms jawOpen={jaw:.2f}", (10, 30),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 0), 2)
        cv2.imwrite(str(out / f"overlay_{i:04d}.jpg"), img)
        tiles.append(cv2.resize(img, (480, int(480 * h / w))))

    if tiles:
        cols = 3
        while len(tiles) % cols:
            tiles.append(np.zeros_like(tiles[0]))
        rows = [np.hstack(tiles[k:k + cols]) for k in range(0, len(tiles), cols)]
        cv2.imwrite(str(out / "contact_sheet.jpg"), np.vstack(rows))
        print(f"  saved overlays + contact_sheet.jpg to {out}/")
        print("  <- check: green dots sit on the face, red dots sit on the irises")
    return df


# ----------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("--fps", type=int, default=10)
    ap.add_argument("--model", default="face_landmarker.task")
    ap.add_argument("--out", default="debug_out")
    a = ap.parse_args()

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    if not Path(a.video).exists():
        sys.exit(f"video not found: {a.video}")
    if not Path(a.model).exists():
        sys.exit(f"model not found: {a.model} (download face_landmarker.task first)")

    ts = test_v0(a.video, a.fps, out)
    if ts is not None:
        test_v1(a.video, a.fps, a.model, out, len(ts))

    failed = [r for r in results if not r[1]]
    print(f"\n=== {len(results) - len(failed)}/{len(results)} checks passed ===")
    for label, _, detail in failed:
        print(f"  FAILED: {label} {detail}")
    print("Automated checks can't see orientation or alignment: open the saved images.")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
