"""Pre-handover checks for the LinkedIn cut.

    python -m render.check_cut output/renders/linkedin_4x5/galaxy_collision_4x5.mp4

Checks: container/stream spec, frame 0, motion (frame-to-frame difference), hard cuts, clock vs
snapshot times, snapshots behind every frame, text vs galaxy nuclei, text inside the
margins, on-screen numbers vs measured metrics.  Writes <clip>_checks.txt and a
phone-size (390 px wide) contact sheet <clip>_phone.png.
"""
import argparse
import csv
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
from nbody.io import read_json, read_snapshot_header  # noqa: E402


def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-count_frames",
                          "-of", "json", str(path)], capture_output=True, text=True, check=True).stdout
    return json.loads(out)


def moov_before_mdat(path):
    data = Path(path).read_bytes()[: 1 << 20]
    i, order = 0, []
    while i + 8 <= len(data):
        size = int.from_bytes(data[i:i + 4], "big")
        typ = data[i + 4:i + 8].decode("latin1")
        order.append(typ)
        if size < 8:
            break
        i += size
    return "moov" in order and ("mdat" not in order or order.index("moov") < order.index("mdat"))


def decode_gray(path, w, h):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-vf", f"scale={w}:{h},format=gray",
                          "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, h, w).astype(np.float32)


def decode_frame(path, n, W, H):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-vf", f"select=eq(n\\,{n})",
                          "-vsync", "0", "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(H, W, 3)


def runs(mask):
    out, start = [], None
    for i, v in enumerate(list(mask) + [False]):
        if v and start is None:
            start = i
        if not v and start is not None:
            out.append((start, i - 1))
            start = None
    return out


def check_solver(lay, rows, run_dirs, metrics, check, lines, shown, t_end):
    """Solver-math cut: every number on screen recomputed here from the run's own files."""
    import csv as _csv
    run_dir = run_dirs[0]
    with open(run_dir / "energy.csv") as fh:
        log = list(_csv.DictReader(fh))
    n_steps = len(log) - 1
    E = np.array([float(r["energy"]) for r in log])
    dE = np.abs(E - E[0]) / abs(E[0])
    sim = __import__("yaml").safe_load((run_dir / "params.yaml").read_text())["simulation"]
    dt = float(sim["dt_myr"])
    readout = lambda k: f"energy error {100 * dE[k]:.3f}%"
    expect = {
        "update interval (dt)": "recalculated every " + ("million years" if dt == 1 else f"{dt:g} million years"),
        "final energy error": f"energy error {100 * dE[-1]:.3f}%",
        "end time": f"{t_end:.1f} billion years later",
    }
    for k, s in expect.items():
        check(s in shown, f"on-screen '{s}' ({k}) matches the run's files")
    # any repository link on screen is this repository (its git remote)
    import re
    import subprocess
    links = sorted(set(re.findall(r"github\.com/[\w.-]+/[\w.-]+", shown)))
    if links:
        remote = subprocess.run(["git", "-C", str(REPO), "remote", "get-url", "origin"],
                                capture_output=True, text=True).stdout.strip()
        repo = re.sub(r"\.git$", "", re.sub(r"^.*github\.com[/:]", "github.com/", remote))
        check(all(l.lower() == repo.lower() for l in links),
              f"on-screen link {', '.join(links)} == git remote ({repo or 'none'})")
    # energy.csv agrees with the snapshots it was logged with
    bad_e = sum(abs(float(r["total_energy"]) - E[int(r["step"])]) > 1e-6 * abs(E[0]) for r in rows)
    check(bad_e == 0, f"energy.csv energy == snapshot energy on every shown frame ({bad_e} mismatches)")
    n_live, bad = {}, {}
    for fr, r in zip(lay["frames"], rows):
        k = int(r["step"])
        for key, txt in (fr.get("live") or {}).items():
            n_live[key] = n_live.get(key, 0) + 1
            if key == "readout":
                want = readout(k)
            else:
                want = object()                 # unknown live value: never counts as verified
            if txt != want:
                bad[key] = bad.get(key, 0) + 1
    check(sum(bad.values()) == 0,
          "live solver numbers equal the run's values on their frame (" +
          ", ".join(f"{k} {n_live[k]} checked / {bad.get(k, 0)} wrong" for k in n_live) + ")")
    for b in lay.get("beats", []):
        lines.append(f"      beat '{b['what']}': frames {b['start']}-{b.get('end', b.get('lock'))} "
                     f"({b['start'] / 30:.2f}-{b.get('end', b.get('lock', 0)) / 30:.2f} s)")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("clip")
    ap.add_argument("--static-threshold", type=float, default=0.25,
                    help="mean |frame diff| (0-255 grey levels, sim area) below which a frame counts as near-static")
    ap.add_argument("--cut-ratio", type=float, default=3.0,
                    help="a frame change larger than this multiple of its neighbours' counts as a hard cut")
    a = ap.parse_args(argv)
    clip = Path(a.clip)
    d = clip.parent
    rows = list(csv.DictReader(open(d / "frames_manifest.csv")))
    lay = json.loads((d / "frames_layout.json").read_text())
    metrics = json.loads((REPO / lay["metrics_file"]).read_text())
    lines, ok = [], True

    def check(cond, msg):
        nonlocal ok
        lines.append(("PASS " if cond else "FAIL ") + msg)
        ok &= bool(cond)

    # 1. container / stream spec
    p = probe(clip)
    v = [s for s in p["streams"] if s["codec_type"] == "video"][0]
    aud = [s for s in p["streams"] if s["codec_type"] == "audio"]
    num, den = v["r_frame_rate"].split("/")
    fps = float(num) / float(den)
    nfr = int(v["nb_read_frames"])
    dur = nfr / fps
    check(19.0 <= dur <= 22.0, f"duration {dur:.3f} s ({nfr} frames) within 19-22 s")
    check((v["width"], v["height"]) == (1080, 1350), f"size {v['width']}x{v['height']}")
    check(abs(fps - 30) < 1e-6, f"frame rate {fps:g} fps")
    check(v["codec_name"] == "h264" and v["pix_fmt"] == "yuv420p", f"codec {v['codec_name']}, {v['pix_fmt']}")
    check(len(aud) == 0, f"no audio streams ({len(aud)})")
    check(moov_before_mdat(clip), "faststart (moov atom before mdat)")
    check(nfr == len(rows), f"video frames ({nfr}) == manifest rows ({len(rows)})")
    lines.append(f"      file size {clip.stat().st_size / 1e6:.1f} MB, bitrate {int(p['format']['bit_rate']) / 1e6:.1f} Mb/s")

    W, H = 1080, 1350
    # 2. frame 0
    f0 = decode_frame(clip, 0, W, H).astype(float)
    sim_band = f0[400:1150]
    head = [b for b in lay["frames"][0]["boxes"] if b[0] == "headline"]
    check(rows[0]["segment"] == "opener" and len(head) >= 1, "frame 0 is the opener and carries the headline")
    check(f0.mean() > 2.0 and sim_band.max() > 200,
          f"frame 0 is not blank (mean level {f0.mean():.1f}, brightest sim pixel {sim_band.max():.0f})")
    if head:
        x0, y0, x1, y1 = [int(v) for v in head[0][1:]]
        check(f0[y0:y1, x0:x1].max() > 240, "headline pixels present in frame 0")

    # 3. motion: mean |difference| between consecutive frames, sim area only (and whole frame)
    g = decode_gray(clip, 270, 338)
    y_top, y_bot = int(400 / H * 338), int(1150 / H * 338)
    dsim = np.abs(np.diff(g[:, y_top:y_bot], axis=0)).mean(axis=(1, 2))
    dall = np.abs(np.diff(g, axis=0)).mean(axis=(1, 2))
    near = dsim < a.static_threshold
    stretches = [(s, e) for s, e in runs(near) if (e - s + 1) / fps > 1.0]
    lines.append(f"      motion (sim area, grey levels/frame): min {dsim.min():.2f}, median {np.median(dsim):.2f}, "
                 f"max {dsim.max():.2f}; threshold for 'near-static' {a.static_threshold}")
    segs = [r["segment"] for r in rows]
    for sname in ("opener", "setup", "process", "result", "endcard"):
        idx = [i for i in range(len(dsim)) if segs[i + 1] == sname and segs[i] == sname]
        if idx:
            lines.append(f"      {sname:8s} frame diff: min {dsim[idx].min():.2f}  median {np.median(dsim[idx]):.2f}")
    longest = max(((e - s + 1) / fps for s, e in runs(near)), default=0.0)
    check(not stretches, f"no near-static stretch longer than 1 s (longest {longest:.2f} s)")
    for s, e in stretches:
        lines.append(f"      static stretch frames {s}-{e + 1} ({(e - s + 1) / fps:.2f} s)")
    # hard cuts: one frame change far above the changes around it (the picture jumps or snaps)
    ratio = np.array([dsim[i] / max(float(np.median(np.r_[dsim[max(0, i - 8):i], dsim[i + 1:i + 9]])), 1e-6)
                      for i in range(len(dsim))])
    worst = int(np.argmax(ratio))
    check(ratio.max() <= a.cut_ratio,
          f"no hard cuts (largest frame change {ratio.max():.1f}x its neighbours, frames {worst}-{worst + 1}; "
          f"limit {a.cut_ratio:g}x)")
    for i in np.flatnonzero(ratio > a.cut_ratio):
        lines.append(f"      hard cut frames {i}-{i + 1} ({(i + 1) / fps:.2f} s): {ratio[i]:.1f}x")

    # 4. snapshots behind every frame, time and clock
    run_dirs = {str(Path(r["snapshot_file"]).parent.parent) for r in rows}
    metas = {k: read_json(REPO / k / "run_meta.json") for k in run_dirs}
    bad, badclock = 0, 0
    for r in rows:
        sp = REPO / r["snapshot_file"]
        hd = read_snapshot_header(sp) if sp.exists() else None
        if hd is None or int(hd["step"]) != int(r["step"]) or abs(float(hd["time_gyr"]) - float(r["time_gyr"])) > 1e-9:
            bad += 1
        if r["segment"] != "opener" and r["clock_text"] != f"{float(r['time_gyr']):.2f} billion years":
            badclock += 1
    check(bad == 0, f"every frame is a saved snapshot whose step/time match the manifest ({bad} bad)")
    check(badclock == 0, f"clock text == snapshot time on every frame ({badclock} mismatches)")
    t = np.array([float(r["time_gyr"]) for r in rows])
    mono = all(np.all(np.diff(t[[i for i, s in enumerate(segs) if s == sname]]) >= 0)
               for sname in set(segs))
    check(mono, "simulation time never decreases within a segment")
    first_result = segs.index("result")
    t_end = metrics["t_end_gyr"]
    check(abs(t[first_result] - t_end) < 1e-9 and rows[first_result]["clock_text"].startswith(f"{t_end:.2f}"),
          f"clock reaches {t_end:.2f} billion years by the result card (frame {first_result}, "
          f"{first_result / fps:.2f} s)")
    E0 = list(metas.values())[0]["E0"]
    dE = max(abs(float(r["total_energy"]) - E0) / abs(E0) for r in rows)
    check(dE < 0.01, f"energy drift on shown frames {dE:.2e} < 1 %")

    # 5. text: inside margins / frame, never on a galaxy nucleus
    out_of_bounds, on_core, min_gap = 0, 0, 1e9
    core_r = 40.0
    for fr in lay["frames"]:
        for kind, x0, y0, x1, y1 in fr["boxes"]:
            if kind != "bar" and (x0 < 64 - 4 or x1 > W - 64 + 4 or y0 < 0 or y1 > H):
                out_of_bounds += 1
            if kind == "bar":
                continue
            for nx, ny in fr["nuclei_px"]:
                dx = max(x0 - nx, 0, nx - x1)
                dy = max(y0 - ny, 0, ny - y1)
                gap = float(np.hypot(dx, dy))
                min_gap = min(min_gap, gap)
                if gap < core_r:
                    on_core += 1
    check(out_of_bounds == 0, f"all text inside the 64 px side margins and the frame ({out_of_bounds} boxes outside)")
    check(on_core == 0, f"no text within {core_r:.0f} px of a galaxy nucleus (closest {min_gap:.0f} px)")
    import yaml
    cfgp = REPO / lay["render_config"] if not Path(lay["render_config"]).is_absolute() else Path(lay["render_config"])
    rc = yaml.safe_load(cfgp.read_text())
    an = rc.get("annotations")
    if an and an.get("style") == "math":
        sizes = {k[:-3]: v for k, v in an.items() if k.endswith("_px")}
    else:
        sizes = ({"headline": an["headline_px"], "title": an["result_px"], "label": an["label_px"],
                  "clock": an["clock_px"]} if an else {"headline": 68, "caption": 48, "clock": 48})
    from render.annotate import SUP_SCALE
    if an and an.get("style") == "math":
        sizes["superscript"] = round(sizes["equation"] * SUP_SCALE)
    check(min(sizes.values()) >= 34, f"text sizes {sizes} px (minimum 34 px)")

    # 6. on-screen numbers vs measured metrics
    vals = lay["values"]
    shown = " | ".join(sorted({s for fr in lay["frames"] for s in fr["texts"].values()}))
    if "solver" in lay:
        check_solver(lay, rows, [REPO / d for d in sorted(run_dirs)], metrics, check, lines, shown, t_end)
        expect = {}
    else:
        expect = {
        "stars": f"{metrics['n_stars']:,}",
        "first pass": f"{metrics['first_pass']['separation_kpc']:.1f} kpc",
        "tails": f"{metrics.get('tails_longest', metrics['first_apocentre'])['tail_reach_kpc']:.0f} kpc",
        "merge": f"{metrics['nuclei_merge_gyr']['1_kpc']:.2f} billion years",
        "flung": f"{100 * metrics['flung_out']['fraction']:.1f}%",
        "end time": f"{t_end:.1f} billion years later",
        }
    for k, s in expect.items():
        check(s in shown, f"on-screen '{s}' ({k}) matches the measured value")
    # live counters: every displayed live value equals that frame's measured value
    ser = metrics["series"]
    k_of = {int(s): k for k, s in enumerate(ser["step"])}
    tk = metrics.get("tails_longest", metrics["first_apocentre"])
    g = int(max(range(2), key=lambda i: tk["tail_reach_kpc_per_galaxy"][i]))
    reach_g = ser["tail_reach_a" if g == 0 else "tail_reach_b"] if "tail_reach_a" in ser else None
    n_live, bad_live = 0, 0
    for fr, r in zip(lay["frames"], rows):
        k = k_of[int(r["step"])]
        for key, txt in (fr.get("live") or {}).items():
            if key not in ("separation", "tail"):
                continue                      # solver numbers are checked in check_solver
            n_live += 1
            want = (f"{ser['separation_kpc'][k]:.1f} kpc apart" if key == "separation"
                    else f"tail {reach_g[k]:.0f} kpc" if key == "tail" and reach_g else None)
            if want is not None and txt != want:
                bad_live += 1
    if n_live:
        check(bad_live == 0, f"live counters equal the measured value on their frame ({n_live} checked, {bad_live} wrong)")
    for c in lay["callouts"]:
        lines.append(f"      callout '{c['text']}': event at {c['event_gyr']:.3f} Gyr, appears at frame "
                     f"{c['start']} ({c['start'] / fps:.2f} s, snapshot t = {c['frame_time_gyr']:.3f} Gyr), "
                     f"on screen {c['len'] / fps:.2f} s")

    # 7. phone-size contact sheet
    picks = lay.get("sheet_frames") or ([0, segs.index("setup") + 30] + [c["start"] + 20 for c in lay["callouts"]] +
                                        [first_result + 60, segs.index("endcard") + 40])
    tiles = []
    for n in picks:
        fr = Image.fromarray(decode_frame(clip, n, W, H)).resize((390, 488), Image.LANCZOS)
        ImageDraw.Draw(fr).text((6, 470), f"{n / fps:.1f}s", fill=(255, 80, 80))
        tiles.append(fr)
    sheet = Image.new("RGB", (390 * len(tiles), 488), (40, 40, 40))
    for i, tl in enumerate(tiles):
        sheet.paste(tl, (i * 390, 0))
    sheet.save(clip.with_name(clip.stem + "_phone.png"))
    lines.append(f"      phone-size sheet: {clip.with_name(clip.stem + '_phone.png').name} (frames {picks})")

    lines.append("RESULT: " + ("ALL CHECKS PASSED" if ok else "CHECKS FAILED"))
    rep = "\n".join(lines)
    clip.with_name(clip.stem + "_checks.txt").write_text(rep + "\n")
    print(rep)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
