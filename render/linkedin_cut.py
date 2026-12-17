"""LinkedIn 4:5 cut: opener -> setup -> process -> result -> end card.

    python -m render.linkedin_cut render/configs/linkedin_4x5.yaml [--workers 4]
    python -m render.linkedin_cut render/configs/linkedin_4x5.yaml --frames 0,60,200   # stills only

Every frame is drawn from one saved snapshot (no interpolation).  The clock shows each
frame's snapshot time.  Every number on screen is formatted from the run's measured
metrics (render/cut_metrics.py -> <run>/cut_metrics.json), never typed in by hand.
Presentation only: camera path, colours, glow, text.

Outputs in the config's ``out`` folder: frames/, the MP4, frames_manifest.csv (frame ->
snapshot, step, time, clock text) and frames_layout.json (text boxes and projected galaxy
nuclei per frame, used by render/check_cut.py).
"""
import argparse
import csv
import hashlib
import json
import os
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
from pathlib import Path

import numpy as np
import yaml
from PIL import Image, ImageDraw, ImageFont

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
from nbody.io import read_json, read_snapshot, read_snapshot_header  # noqa: E402
from nbody.params import git_commit  # noqa: E402
from render.camera import Camera, Curve  # noqa: E402
from render.render import Renderer, _abs, sha256_file  # noqa: E402

FONT = "/usr/share/fonts/opentype/inter/Inter-Bold.otf"
WHITE = (255, 255, 255)


@lru_cache(maxsize=32)
def font(size):
    return ImageFont.truetype(FONT, int(size), layout_engine=ImageFont.Layout.RAQM)


# ----------------------------------------------------------------------------- layout
class Layout:
    def __init__(self, W, H, cfg):
        self.W, self.H = W, H
        self.M = int(cfg.get("margin", 64))
        self.h_size = int(cfg.get("headline_px", 68))
        self.c_size = int(cfg.get("caption_px", 48))
        self.k_size = int(cfg.get("clock_px", 48))
        self.top = int(cfg.get("top", 64))
        self.h_lead = 1.16
        self.c_lead = 1.22
        self.caption_top = self.top + int(2 * self.h_size * self.h_lead) + int(cfg.get("gap", 26))
        self.bar_h = int(cfg.get("bar_px", 6))
        self.bar_y = H - self.M - self.bar_h
        self.clock_base = self.bar_y - int(cfg.get("clock_gap", 26))


def wrap(draw, text, fnt, max_w):
    """Explicit line breaks ("\n") first, then greedy wrapping inside each line."""
    lines = []
    for para in text.split("\n"):
        words, cur = para.split(" "), ""
        for w in words:
            trial = (cur + " " + w).strip()
            if draw.textlength(trial, font=fnt) <= max_w or not cur:
                cur = trial
            else:
                lines.append(cur)
                cur = w
        if cur:
            lines.append(cur)
    return lines


def draw_overlay(im, st, L):
    """Draw the text/clock state onto a PIL RGB image; return (image, text boxes)."""
    layer = Image.new("RGBA", im.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    boxes = []
    maxw = L.W - 2 * L.M

    def text_block(text, size, top, lead, alpha, kind, center=False):
        if not text or alpha <= 0.003:
            return
        f = font(size)
        a = int(round(255 * alpha))
        asc = f.getmetrics()[0]
        for k, line in enumerate(wrap(d, text, f, maxw)):
            y = top + asc + k * size * lead
            x = L.W / 2 if center else L.M
            anchor = "ms" if center else "ls"
            d.text((x, y), line, font=f, fill=WHITE + (a,), anchor=anchor,
                   stroke_width=3, stroke_fill=(0, 0, 0, a))
            b = d.textbbox((x, y), line, font=f, anchor=anchor)
            boxes.append([kind, *[float(v) for v in b]])

    center = st.get("center", False)
    for key, size, top, lead, kind in (("headline", L.h_size, L.top, L.h_lead, "headline"),
                                       ("headline2", L.h_size, L.top, L.h_lead, "headline"),
                                       ("caption", L.c_size, L.caption_top, L.c_lead, "caption"),
                                       ("caption2", L.c_size, L.caption_top, L.c_lead, "caption")):
        text_block(st.get(key), size, top, lead, st.get(key + "_alpha", 1.0), kind, center)
    if st.get("clock") is not None:
        a = int(round(255 * st.get("clock_alpha", 1.0)))
        f = font(L.k_size)
        d.text((L.M, L.clock_base), st["clock"], font=f, fill=WHITE + (a,), anchor="ls",
               stroke_width=3, stroke_fill=(0, 0, 0, a))
        boxes.append(["clock", *[float(v) for v in d.textbbox((L.M, L.clock_base), st["clock"], font=f, anchor="ls")]])
        y0, y1 = L.bar_y, L.bar_y + L.bar_h
        d.rectangle([L.M, y0, L.W - L.M, y1], fill=(70, 70, 70, a))
        p = float(np.clip(st.get("progress", 0.0), 0, 1))
        if p > 0:
            d.rectangle([L.M, y0, L.M + p * (L.W - 2 * L.M), y1], fill=WHITE + (a,))
        boxes.append(["bar", float(L.M), float(y0), float(L.W - L.M), float(y1)])
    out = Image.alpha_composite(im.convert("RGBA"), layer).convert("RGB")
    return out, boxes


# ----------------------------------------------------------------------------- plan
def staircase(s_start, s_end, n, keys, dt_myr):
    """n integer steps from s_start to exactly s_end following a speed curve
    [[t_gyr, myr_per_frame], ...] (geometric interpolation), scaled to fit."""
    keys = sorted((float(t) * 1e3, float(v)) for t, v in keys)
    tk = np.array([k[0] for k in keys])
    lv = np.log([k[1] for k in keys])

    def build(scale):
        s, out = s_start, [s_start]
        while len(out) < n:
            sp = scale * np.exp(np.interp(s * dt_myr, tk, lv)) / dt_myr
            s = s + max(1, int(round(sp)))
            out.append(s)
        return out

    lo, hi = 1e-3, 1e3
    for _ in range(200):
        mid = np.sqrt(lo * hi)
        if build(mid)[-1] <= s_end:
            lo = mid
        else:
            hi = mid
    out = build(lo)
    diff = s_end - out[-1]
    # spread the remainder (+1 step) over the last `diff` frames so the clip ends exactly at s_end
    for k in range(diff):
        for j in range(len(out) - 1 - k, len(out)):
            out[j] += 1
    assert out[-1] == s_end and all(b > a for a, b in zip(out, out[1:]))
    return out


def ease(x):
    x = min(max(x, 0.0), 1.0)
    return x * x * (3 - 2 * x)


def orbit_progress(u, u1):
    """End-orbit progress for u in [0, 1]: starts at rest, accelerates over [0, u1], then moves at
    constant speed; continuous position and speed, reaches 1 at u = 1.  u1 = 0 gives linear."""
    if u1 <= 0:
        return u
    a = 1.0 / (u1 * (2.0 - u1))
    return a * u * u if u < u1 else a * (u1 * u1 + 2.0 * u1 * (u - u1))


def fill(template, values):
    return template.format(**values) if template else None


def plan(cfg, metrics, meta):
    dt = float(meta["dt_myr"])
    have = set(int(s) for s in meta["render_steps"])
    seg = cfg["segments"]
    fps = int(cfg.get("fps", 30))
    t_end = float(metrics["t_end_gyr"])
    s_end = int(round(t_end * 1e3 / dt))
    vals = {
        "n_stars": metrics["n_stars"],
        "first_pass_kpc": metrics["first_pass"]["separation_kpc"],
        "tail_reach_kpc": metrics["tails_longest"]["tail_reach_kpc"],
        "merge_gyr": metrics["nuclei_merge_gyr"]["1_kpc"],
        "flung_pct": 100.0 * metrics["flung_out"]["fraction"],
        "t_end": t_end,
    }
    events = {"first_pass": metrics["first_pass"]["time_gyr"],
              "first_apocentre": metrics["first_apocentre"]["time_gyr"],
              "tails_longest": metrics["tails_longest"]["time_gyr"],
              "nuclei_merge": metrics["nuclei_merge_gyr"]["1_kpc"]}
    T = cfg["text"]
    frames = []

    o = seg["opener"]
    s0 = int(round(float(o["start_gyr"]) * 1e3 / dt))
    k = int(round(float(o["every_myr"]) / dt))
    n_o, dip = int(o["frames"]), int(o.get("fade_out_frames", 0))
    for i in range(n_o):
        fr = {"segment": "opener", "step": s0 + i * k,
              "push": float(o["push_in"]) * i / (n_o - 1),
              "dscale": float(o.get("distance_scale", 1.0))}
        if o.get("rotate_deg"):
            fr["spin"] = float(o["rotate_deg"]) * i / (n_o - 1)
        if dip and i >= n_o - dip:            # dip to black: the opener is a later moment, the
            fr["dim"] = ease((n_o - i) / (dip + 1))   # setup starts again at t = 0
        frames.append(fr)
    su = seg["setup"]
    k = int(round(float(su["every_myr"]) / dt))
    fin = int(su.get("fade_in_frames", 0))
    for i in range(int(su["frames"])):
        fr = {"segment": "setup", "step": i * k}
        if i < fin:
            fr["dim"] = ease((i + 1) / (fin + 1))
        frames.append(fr)
    pr = seg["process"]
    start = frames[-1]["step"] + k
    for s in staircase(start, s_end, int(pr["frames"]), pr["speed"], dt):
        frames.append({"segment": "process", "step": s})
    n_res = int(seg["result"]["frames"])
    n_tail = n_res + int(seg["endcard"]["frames"])
    dim_end = float(seg["endcard"].get("dim", 0.55))
    dim_n = int(seg["endcard"].get("dim_frames", 0))
    u1 = float(cfg["camera"].get("end_orbit_ease", 0.0))
    for i in range(n_tail):
        fr = {"segment": "result" if i < n_res else "endcard", "step": s_end,
              "orbit": orbit_progress(i / (n_tail - 1), u1)}
        if i >= n_res:                        # end card: the galaxy dims (over dim_frames)
            j = i - n_res + 1
            fr["dim"] = dim_end if j >= dim_n else 1.0 - (1.0 - dim_end) * ease(j / dim_n)
        frames.append(fr)
    missing = [f["step"] for f in frames if f["step"] not in have]
    if missing:
        raise SystemExit(f"snapshots missing for steps {missing[:5]}...")

    # text and clock state
    fade = int(cfg.get("fade_frames", 6))
    callouts = []
    proc_idx = [i for i, f in enumerate(frames) if f["segment"] == "process"]
    for c in T["callouts"]:
        te = events[c["at"]]
        first = next(i for i in proc_idx if frames[i]["step"] * dt / 1e3 >= te - 1e-9)
        callouts.append({"key": c["at"], "text": fill(c["text"], vals), "start": first, "event_gyr": te,
                         "frame_time_gyr": frames[first]["step"] * dt / 1e3,
                         "len": int(round(float(c.get("seconds", 1.4)) * fps))})
    for a, b in zip(callouts, callouts[1:]):
        a["len"] = min(a["len"], b["start"] - a["start"])
    res0 = next(i for i, f in enumerate(frames) if f["segment"] == "result")
    end0 = next(i for i, f in enumerate(frames) if f["segment"] == "endcard")
    set0 = next(i for i, f in enumerate(frames) if f["segment"] == "setup")
    for i, f in enumerate(frames):
        t = f["step"] * dt / 1e3
        st = {}
        if f["segment"] in ("opener", "setup", "process"):
            st["headline"] = T["headline"]
        if f["segment"] == "setup":
            st["caption"] = fill(T.get("setup", ""), vals)
            st["caption_alpha"] = ease((i - set0 + 1) / fade)
        if f["segment"] == "process":
            # the setup caption fades out over the first frames of the process
            p0 = proc_idx[0]
            if i - p0 < fade:
                st["caption"] = fill(T.get("setup", ""), vals)
                st["caption_alpha"] = 1 - ease((i - p0 + 1) / fade)
            for c in callouts:
                j = i - c["start"]
                if 0 <= j < c["len"]:
                    st["caption2"] = c["text"]
                    st["caption2_alpha"] = min(ease((j + 1) / fade), ease((c["len"] - j) / fade))
        if f["segment"] == "result":
            j = i - res0
            half = max(1, fade // 2)
            # sequential: the old headline is gone before the new one appears (no overlap)
            st["headline"] = T["headline"]
            st["headline_alpha"] = 1 - ease((j + 1) / half)
            st["headline2"] = fill(T["result_1"], vals)
            st["headline2_alpha"] = ease((j + 1 - half) / fade)
            st["caption"] = fill(T["result_2"], vals)
            st["caption_alpha"] = ease((j + 1 - half - fade) / fade)
            if end0 - i <= fade:              # fade out into the end card
                a = ease((end0 - i) / fade)
                st["headline2_alpha"] *= a
                st["caption_alpha"] *= a
        if f["segment"] == "endcard":
            j = i - end0
            st["headline"] = fill(T["end_1"], vals)
            st["headline_alpha"] = ease((j + 1) / fade)
            st["caption"] = fill(T["end_2"], vals)
            st["caption_alpha"] = ease((j + 1) / fade)
        if f["segment"] != "opener":
            st["clock"] = T["clock"].format(t=t)
            st["progress"] = t / t_end
            if f["segment"] == "setup":
                st["clock_alpha"] = ease((i - set0 + 1) / fade)
        f["time_gyr"] = t
        f["state"] = st
        f["frame"] = i
    return frames, callouts, vals


# ----------------------------------------------------------------------------- camera
class CutCamera:
    def __init__(self, cfg, W, H, t_end):
        c = cfg["camera"]
        self.c_dist = Curve(c["distance_kpc"]) if c.get("distance_kpc") != "auto" else Curve(300.0)
        self.c_elev = Curve(c["elevation_deg"])
        self.c_az = Curve(c.get("azimuth_keys", 0.0))
        self.c_roll = Curve(c.get("roll_deg", 0.0))
        self.az0 = float(c.get("azimuth_deg", 0.0))
        self.fov = float(c.get("fov_deg", 38.0))
        self.shift = float(c.get("shift_y_px", 0.0))
        self.orbit_deg = float(c.get("end_orbit_deg", 20.0))
        self.end_zoom = float(c.get("end_zoom", 0.06))
        self.t_end = t_end
        self.W, self.H = W, H

    def params(self, f):
        t = f["time_gyr"] if f["segment"] not in ("result", "endcard") else self.t_end
        dist = f["dist"] if "dist" in f else self.c_dist(t)
        az = self.az0 + self.c_az(t)
        if "push" in f:
            dist *= (1.0 if "dist" in f else f.get("dscale", 1.0)) * (1.0 - f["push"])
        if "spin" in f:                       # opener: slow turn so the hook never looks frozen
            az += f["spin"]
        if "orbit" in f:
            az += self.orbit_deg * f["orbit"]
            dist *= 1.0 - self.end_zoom * f["orbit"]
        return dict(dist=dist, az=az, el=self.c_elev(t), roll=self.c_roll(t))

    def make(self, f, ss=1):
        p = self.params(f)
        return Camera([0, 0, 0], p["dist"], p["az"], p["el"], self.fov, self.W * ss, self.H * ss,
                      p["roll"], self.shift * ss)


# ----------------------------------------------------------------------------- auto-framing
def required_distance(pos, cam_basis, f, cx, cy, box, pct):
    """Smallest camera distance (kpc) that puts `pct` % of the points inside `box`
    (x0, x1, y0, y1 in pixels) under the exact perspective projection."""
    x0, x1, y0, y1 = box
    right, up, fwd = cam_basis
    u, v, w = pos @ right, pos @ up, pos @ (-fwd)       # w: towards the camera
    req = np.full(len(pos), -np.inf)
    req = np.maximum(req, np.where(u > 0, w + f * u / (x1 - cx), -np.inf))
    req = np.maximum(req, np.where(u < 0, w + f * (-u) / (cx - x0), -np.inf))
    req = np.maximum(req, np.where(v > 0, w + f * v / (cy - y0), -np.inf))
    req = np.maximum(req, np.where(v < 0, w + f * (-v) / (y1 - cy), -np.inf))
    return float(np.percentile(req, pct))


def autoframe(frames, cfg, R, L, dt):
    """Per-frame camera distance computed from the snapshots so the stars (99.5 % by
    default) stay inside the area between the headline band and the clock.  A running
    maximum keeps containment, then a Gaussian (in video frames) smooths the zoom."""
    from scipy.ndimage import gaussian_filter1d, maximum_filter1d
    a = cfg["camera"].get("auto", {})
    pct = float(a.get("percentile", 99.5))
    pct_end = float(a.get("percentile_result", pct))
    margin = float(a.get("margin", 1.04))
    floor = float(a.get("min_distance_kpc", 120.0))
    win, sig = int(a.get("max_window_frames", 12)), float(a.get("smooth_frames", 8))
    cam = CutCamera(cfg, R.W, R.H, frames[-1]["time_gyr"])
    top_default = L.caption_top + 2 * L.c_size * L.c_lead + 12
    tops = a.get("box_top", {})                 # optional per-group override (annotation layout)
    box = (L.M, R.W - L.M, top_default, float(a.get("box_bottom", L.clock_base - L.k_size - 12)))
    boxes = {}
    fpx = 0.5 * R.H / np.tan(np.radians(cam.fov) / 2)
    cx, cy = 0.5 * R.W, 0.5 * R.H + cam.shift
    cache = {}

    def need(step, fr, p, bx):
        key = (step, round(fr.get("orbit", 0), 4) if "orbit" in fr else None, p, bx)
        if key not in cache:
            pos = read_snapshot(R.run_dir / "snapshots" / f"snap_{step:07d}.npz")["pos"][R.sel].astype(np.float64)
            c = cam.make({**fr, "dist": 1.0}, 1)
            cache[key] = max(floor, margin * required_distance(pos, c.R, fpx, cx, cy, bx, p))
        return cache[key]

    groups = [["opener"], ["setup", "process"], ["result", "endcard"]]
    for g in groups:
        bx = (box[0], box[1], float(tops.get(g[0], box[2])), box[3])
        boxes[g[0]] = bx
        idx = [i for i, f in enumerate(frames) if f["segment"] in g]
        if g[0] == "result":
            d = need(frames[idx[0]]["step"], frames[idx[0]], pct_end, bx)
            for i in idx:
                frames[i]["dist"] = d
            if a.get("result_blend_frames"):
                # glide from the process framing to the result framing instead of cutting:
                # `before` frames of the process and `after` frames of the result share one eased move
                nb, na = (int(v) for v in a["result_blend_frames"])
                i0 = idx[0]
                d_prev, lo = frames[i0 - 1]["dist"], i0 - nb
                for i in range(max(lo, 0), i0 + na):
                    w = ease((i - lo + 1) / (nb + na + 1))
                    frames[i]["dist"] = (1 - w) * (frames[i]["dist"] if i < i0 else d_prev) + w * d
            continue
        raw = np.array([need(frames[i]["step"], frames[i], pct, bx) for i in idx])
        sm = gaussian_filter1d(maximum_filter1d(raw, size=2 * win + 1, mode="nearest"), sig, mode="nearest")
        for i, d in zip(idx, sm):
            frames[i]["dist"] = float(max(d, raw[idx.index(i)]))
    return boxes


# ----------------------------------------------------------------------------- frame cache
# Clean galaxy frames (no text) are cached by a key over everything that sets their pixels:
# snapshot and particle-table contents, camera, style, frame size and the renderer code.
# A change that only touches the text therefore re-uses every frame; anything that changes
# the pixels changes the key, so a stale image can never be picked up.
CACHE_DIR = REPO / "output" / "cache" / "frames"
PIXEL_CODE = [REPO / "render" / "render.py", REPO / "render" / "camera.py"]


def pixel_keys(frames, cfg, R, cam):
    code = hashlib.sha256(b"".join(p.read_bytes() for p in PIXEL_CODE)).hexdigest()
    static = sha256_file(R.run_dir / "static.npz")
    snap_sha = {}
    for f in frames:
        if f["step"] not in snap_sha:
            snap_sha[f["step"]] = sha256_file(R.run_dir / "snapshots" / f"snap_{f['step']:07d}.npz")
    for f in frames:
        key = {"v": 1, "code": code, "static": static, "snap": snap_sha[f["step"]],
               "cam": {k: repr(float(v)) for k, v in cam.params(f).items()},
               "fov": repr(float(cam.fov)), "shift": repr(float(cam.shift)), "size": [R.W, R.H],
               "style": R.style, "dim": f.get("dim", 1.0),
               "frame": f["frame"] if R.style.get("dither", True) else None}
        f["pixel_key"] = hashlib.sha256(json.dumps(key, sort_keys=True, default=str).encode()).hexdigest()


# ----------------------------------------------------------------------------- render
_G = {}


def _init(cfg, metrics_path):
    R = Renderer(cfg)
    m = json.loads(Path(metrics_path).read_text())
    _G.update(R=R, cfg=cfg, cam=CutCamera(cfg, R.W, R.H, m["t_end_gyr"]),
              L=Layout(R.W, R.H, cfg.get("layout", {})),
              nuc={int(s): (a, b) for s, a, b in zip(m["series"]["step"], m["series"]["nucleus_a"],
                                                     m["series"]["nucleus_b"])})


def _work(f):
    R, cam, L = _G["R"], _G["cam"], _G["L"]
    sp = R.run_dir / "snapshots" / f"snap_{f['step']:07d}.npz"
    cached = CACHE_DIR / f"{f['pixel_key']}.png" if f.get("pixel_key") else None
    hit = cached is not None and cached.exists()
    if hit:
        snap = read_snapshot_header(sp)
        im = Image.open(cached).convert("RGB")
    else:
        snap = read_snapshot(sp)
        pos = snap["pos"][R.sel].astype(np.float64)
        c = cam.make(f, R.ss)
        dens, pts = R.splat(pos, c)
        img = R.shade(dens, f["frame"], pts)
        if f.get("dim", 1.0) != 1.0:
            img = img * float(f["dim"])
        im = Image.fromarray((np.clip(img, 0, 1) * 255 + 0.5).astype(np.uint8), "RGB")
        if cached is not None:
            tmp = cached.with_name(f"{cached.stem}.{os.getpid()}.tmp.png")
            im.save(tmp, compress_level=3)
            tmp.replace(cached)
    assert int(snap["step"]) == f["step"]
    if "ops" in f:
        from render.annotate import draw as draw_ops
        im, boxes = draw_ops(im, f["ops"])
    else:
        im, boxes = draw_overlay(im, f["state"], L)
    out = _abs(_G["cfg"]["out"]) / "frames" / f"{f['frame']:05d}.png"
    im.save(out, compress_level=1)
    c1 = cam.make(f, 1)
    na, nb = _G["nuc"][f["step"]]
    px, py, _ = c1.project(np.array([na, nb]))
    nuc = f.get("nuclei_px") or [[float(px[0]), float(py[0])], [float(px[1]), float(py[1])]]
    return {"frame": f["frame"], "boxes": boxes, "nuclei_px": nuc,
            "time_gyr": float(snap["time_gyr"]), "energy": float(snap["energy"]),
            "camera": cam.params(f), "cached": hit}


def encode(frames_dir, fps, mp4, crf):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(fps), "-i",
                    str(Path(frames_dir) / "%05d.png"), "-c:v", "libx264", "-preset", "slow",
                    "-crf", str(crf), "-tune", "film", "-pix_fmt", "yuv420p", "-r", str(fps), "-an",
                    "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                    "-movflags", "+faststart", str(mp4)], check=True)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("config")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--frames", default=None, help="comma-separated frame indices: stills only")
    ap.add_argument("--no-cache", action="store_true", help="re-render every galaxy frame (ignore the frame cache)")
    a = ap.parse_args(argv)
    cfg = yaml.safe_load(Path(a.config).read_text())
    run_dir = _abs(cfg["run"])
    meta = read_json(run_dir / "run_meta.json")
    metrics_path = run_dir / "cut_metrics.json"
    metrics = json.loads(metrics_path.read_text())
    frames, callouts, vals = plan(cfg, metrics, meta)
    box = None
    if cfg["camera"].get("distance_kpc") == "auto":
        R0 = Renderer(cfg)
        box = autoframe(frames, cfg, R0, Layout(R0.W, R0.H, cfg.get("layout", {})), float(meta["dt_myr"]))
        print(f"auto-framing: distance {min(f['dist'] for f in frames):.0f}-{max(f['dist'] for f in frames):.0f} kpc, "
              f"safe boxes {box}", flush=True)
    live, extra = None, {}
    if cfg.get("annotations"):
        cam0 = CutCamera(cfg, int(cfg["width"]), int(cfg["height"]), float(metrics["t_end_gyr"]))
        cams = [cam0.make(f, 1) for f in frames]
        metrics["_vals"] = vals
        if cfg["annotations"].get("style") == "math":
            from render.annotate_math import build as build_math
            params = yaml.safe_load((run_dir / "params.yaml").read_text())
            live, extra = build_math(frames, cams, metrics, callouts, cfg, int(cfg["width"]), int(cfg["height"]),
                                     run_dir, params)
            callouts = []                       # no story callouts in this style
        else:
            from render.annotate import build as build_annotations
            live = build_annotations(frames, cams, metrics, callouts, cfg, int(cfg["width"]), int(cfg["height"]))
    if not a.no_cache:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        R1 = Renderer(cfg)
        pixel_keys(frames, cfg, R1, CutCamera(cfg, R1.W, R1.H, float(metrics["t_end_gyr"])))
    out = _abs(cfg["out"])
    (out / "frames").mkdir(parents=True, exist_ok=True)
    todo = frames if a.frames is None else [frames[int(i)] for i in a.frames.split(",")]
    if a.frames is None:
        for old in (out / "frames").glob("*.png"):
            old.unlink()
    print(f"{len(frames)} frames planned ({len(frames) / int(cfg.get('fps', 30)):.2f} s); rendering {len(todo)}",
          flush=True)
    with ProcessPoolExecutor(a.workers, initializer=_init, initargs=(cfg, str(metrics_path))) as ex:
        res = sorted(ex.map(_work, todo, chunksize=2), key=lambda r: r["frame"])
    hits = sum(r["cached"] for r in res)
    print(f"frame cache: {hits} of {len(res)} galaxy frames re-used, {len(res) - hits} rendered", flush=True)
    if a.frames is not None:
        return
    rows = []
    for f, r in zip(frames, res):
        rows.append({"frame": f["frame"], "segment": f["segment"],
                     "snapshot_file": os.path.relpath(run_dir / "snapshots" / f"snap_{f['step']:07d}.npz", REPO),
                     "step": f["step"], "time_gyr": f"{r['time_gyr']:.9f}", "total_energy": f"{r['energy']:.12e}",
                     "clock_text": next((o["text"] for o in f.get("ops", []) if o["type"] == "clock"),
                                        f["state"].get("clock", "")), "sim_git_commit": meta["git_commit"],
                     "param_sha256": meta["param_sha256"]})
    with open(out / "frames_manifest.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    layout = {"width": _G.get("W", None) or cfg["width"], "height": cfg["height"],
              "callouts": callouts, "values": vals,
              "frames": [{"frame": r["frame"], "segment": f["segment"], "boxes": r["boxes"],
                          "nuclei_px": r["nuclei_px"], "camera": r["camera"],
                          "texts": ({f"t{n}": o["text"] for n, o in enumerate(f["ops"]) if o["type"] in ("text", "clock")}
                                    if "ops" in f else {k: v for k, v in f["state"].items() if isinstance(v, str)}),
                          "live": (live[f["frame"]] if live else {})}
                         for f, r in zip(frames, res)],
              "safe_box": box,
              **extra,
              "render_config": str(a.config), "render_config_sha256": sha256_file(a.config),
              "render_git_commit": git_commit(), "metrics_file": os.path.relpath(metrics_path, REPO)}
    (out / "frames_layout.json").write_text(json.dumps(layout))
    mp4 = out / cfg.get("video_name", "galaxy_collision_4x5.mp4")
    encode(out / "frames", int(cfg.get("fps", 30)), mp4, int(cfg.get("crf", 16)))
    print("wrote", mp4)


if __name__ == "__main__":
    main()
