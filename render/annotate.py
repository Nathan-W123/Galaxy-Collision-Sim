"""Scene-anchored, data-driven annotations for the LinkedIn cut.

Text lives next to what it describes instead of in a fixed band:
  * opener      the headline (on screen from frame 0; words settle into place)
  * setup       a phrase above the two galaxies, words revealed one by one, with leader
                lines to both nuclei
  * process     a measuring line between the two nuclei with a live distance counter
                (the separation measured on that frame's snapshot) that locks on
                "First pass: ..."; a ruler along the longer tidal tail whose live length
                (the tail reach measured on that frame) locks on "Tidal tails reach ...";
                the measuring line again as the nuclei close in, locking on
                "Nuclei merge: ..."
  * result      a 30 kpc ring drawn around the remnant, the result phrase, and the
                flung-out fraction pinned to the ring
  * end card    project name and stack
  * always      clock (snapshot time) and a timeline bar with ticks at the three events

All numbers come from cut_metrics.json for the frame's own snapshot.  Label positions are
chosen once per label (a fixed offset from its anchor, valid over the label's whole
lifetime) so text follows the action without jumping, never covers a galaxy nucleus and
stays inside the margins.
"""
import re
from functools import lru_cache

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from scipy.ndimage import gaussian_filter1d

FONT = "/usr/share/fonts/opentype/inter/Inter-Bold.otf"
TNUM = ["tnum"]
WHITE = (255, 255, 255)
GREY = (110, 110, 110)


@lru_cache(maxsize=32)
def font(size):
    return ImageFont.truetype(FONT, int(size), layout_engine=ImageFont.Layout.RAQM)


def ease(x):
    x = min(max(x, 0.0), 1.0)
    return x * x * (3 - 2 * x)


_MEASURE = ImageDraw.Draw(Image.new("RGB", (8, 8)))


SUP_SCALE, SUP_RISE = 0.68, 0.40         # superscript size and rise (fractions of the font size); 0.68 x 50 px = 34 px
_SUP = re.compile(r"^(.*)\^\{([^}]*)\}$")


def split_sup(word):
    """'x^{3/2}' -> ('x', '3/2'); a word without markup -> (word, None)."""
    m = _SUP.match(word)
    return (m.group(1), m.group(2)) if m else (word, None)


def word_width(word, size, feats=None):
    base, sup = split_sup(word)
    w = _MEASURE.textlength(base, font=font(size), features=feats)
    if sup:
        w += _MEASURE.textlength(sup, font=font(round(size * SUP_SCALE)), features=feats)
    return w


def layout_words(text, size, align="left", tnum=False):
    """Word boxes (relative to the block's top-left) for a phrase with explicit '\\n'.
    Tabular figures only for counters (they also widen punctuation in Inter).  A word may end
    in '^{...}': that part is set as a superscript (smaller, raised)."""
    feats = TNUM if tnum else None
    f = font(size)
    asc, desc = f.getmetrics()
    lead = 1.18 * size
    space = _MEASURE.textlength(" ", font=f)
    lines = text.split("\n")
    widths = [sum(word_width(w, size, feats) for w in l.split(" ")) + space * (len(l.split(" ")) - 1)
              for l in lines]
    W = max(widths)
    words = []
    for k, (line, lw) in enumerate(zip(lines, widths)):
        x0 = (W - lw) / 2 if align == "center" else 0.0
        x = x0
        for w in line.split(" "):
            base, sup = split_sup(w)
            words.append({"w": base, "sup": sup, "x": x, "y": k * lead, "base": k * lead + asc,
                          "bw": _MEASURE.textlength(base, font=f, features=feats)})
            x += word_width(w, size, feats) + space
    H = (len(lines) - 1) * lead + asc + desc * 0.6
    return words, W, H


# ----------------------------------------------------------------------------- placement
DIRS = [(-60, "up-right"), (-90, "up"), (-120, "up-left"), (-20, "right"), (-160, "left"),
        (20, "down-right"), (160, "down-left"), (90, "down")]


def box_at(anchor, ang, dist, w, h):
    u = np.array([np.cos(np.radians(ang)), np.sin(np.radians(ang))])
    c = anchor + u * dist + np.array([u[0] * w / 2, u[1] * h / 2])
    return np.array([c[0] - w / 2, c[1] - h / 2, c[0] + w / 2, c[1] + h / 2])


def box_point_dist(b, p):
    dx = max(b[0] - p[0], 0, p[0] - b[2])
    dy = max(b[1] - p[1], 0, p[1] - b[3])
    return float(np.hypot(dx, dy))


def place(anchors, nuclei, w, h, safe, prefer=None, dists=(70, 110, 160, 230), core_clear=60):
    """Choose one (angle, distance) for the label's lifetime; anchors: (n, 2) per frame."""
    x0, x1, y0, y1 = safe
    dirs = DIRS if prefer is None else [d for d in DIRS if d[1] in prefer] + [d for d in DIRS if d[1] not in prefer]
    best = None
    for dist in dists:
        for rank, (ang, _) in enumerate(dirs):
            bad = clamped = 0
            for a, nuc in zip(anchors, nuclei):
                b0 = box_at(a, ang, dist, w, h)
                b = clamp_box(b0, safe)            # judged where it will actually be drawn
                clamped += int(np.any(b != b0))
                if min(box_point_dist(b, n) for n in nuc) < core_clear:
                    bad += 1
            score = (bad, clamped, dist, rank)
            if best is None or score < best[0]:
                best = (score, ang, dist)
        if best[0][0] == 0:
            break
    return best[1], best[2], best[0][0]


def ensure_clear(b, nuclei, safe, clear=60):
    """Per-frame safety net: if a box is still within `clear` px of a nucleus, move it
    vertically (the shorter way that stays inside the safe area) until it is clear."""
    near = [n for n in nuclei if box_point_dist(b, n) < clear]
    if not near:
        return b
    h = b[3] - b[1]
    opts = []
    up = min(n[1] for n in near) - clear - b[3]           # shift so the box ends above
    down = max(n[1] for n in near) + clear - b[1]         # shift so the box starts below
    for dy in (up, down):
        nb = b + np.array([0, dy, 0, dy])
        if nb[1] >= safe[2] and nb[3] <= safe[3] and all(box_point_dist(nb, n) >= clear for n in nuclei):
            opts.append((abs(dy), nb))
    return min(opts, key=lambda o: o[0])[1] if opts else b


def clamp_box(b, safe):
    x0, x1, y0, y1 = safe
    dx = max(x0 - b[0], 0) - max(b[2] - x1, 0)
    dy = max(y0 - b[1], 0) - max(b[3] - y1, 0)
    return b + np.array([dx, dy, dx, dy])


# ----------------------------------------------------------------------------- ops
def text_op(text, size, box, frame, start, end, kind, mode="reveal", align="left",
            stagger=3, dur=6, pulse_at=None, tnum=False):
    return {"type": "text", "text": text, "size": size, "x": float(box[0]), "y": float(box[1]),
            "w": float(box[2] - box[0]), "h": float(box[3] - box[1]),
            "frame": frame, "start": start, "end": end, "kind": kind, "mode": mode,
            "align": align, "stagger": stagger, "dur": dur, "pulse_at": pulse_at, "tnum": tnum}


def env(frame, start, end, dur=6):
    """Fade-in / fade-out envelope of an element living in [start, end)."""
    return min(ease((frame - start + 1) / dur), ease((end - frame) / dur))


def leader(anchor, box, gap=14):
    """Line from the box edge nearest the anchor to just short of the anchor."""
    p = np.array([min(max(anchor[0], box[0]), box[2]), min(max(anchor[1], box[1]), box[3])])
    v = anchor - p
    L = np.linalg.norm(v)
    if L < gap + 8:
        return None
    return [p.tolist(), (anchor - v / L * gap).tolist()]


def build(frames, cams, metrics, callouts, cfg, W, H):
    """Attach a list of drawing ops to every frame (frames[i]['ops']); return the extra
    per-frame data the checker needs (live values)."""
    A = cfg.get("annotations", {})
    M = int(A.get("margin", 64))
    LS = int(A.get("label_px", 46))
    HS = int(A.get("headline_px", 66))
    RS = int(A.get("result_px", 56))
    CS = int(A.get("clock_px", 46))
    bar_y = H - M - 6
    clock_base = bar_y - 22
    safe = (M, W - M, M, clock_base - CS - 56)      # keep labels clear of the clock line
    ser = metrics["series"]
    idx = {int(s): k for k, s in enumerate(ser["step"])}
    sep = np.array(ser["separation_kpc"])
    na, nb = np.array(ser["nucleus_a"]), np.array(ser["nucleus_b"])
    t_end = metrics["t_end_gyr"]
    seg = [f["segment"] for f in frames]
    first = lambda s: seg.index(s)
    last = lambda s: len(seg) - 1 - seg[::-1].index(s)
    T = cfg["text"]
    vals = metrics["_vals"]

    # projected nuclei per frame (final resolution)
    nuc_px = []
    for f, c in zip(frames, cams):
        k = idx[f["step"]]
        px, py, _ = c.project(np.array([na[k], nb[k]]))
        nuc_px.append(np.array([[px[0], py[0]], [px[1], py[1]]]))
    nuc_px = np.array(nuc_px)
    ops = [[] for _ in frames]
    live = [{} for _ in frames]

    def smooth(arr, sig=2.0):
        return gaussian_filter1d(arr, sig, axis=0, mode="nearest") if len(arr) > 3 else arr

    # ---- opener headline: visible from frame 0, words settle upward ----------------------
    o0, o1 = first("opener"), last("opener")
    _, wh, hh = layout_words(T["headline"], HS)
    for i in range(o0, o1 + 1):
        ops[i].append(text_op(T["headline"], HS, (M, M, M + wh, M + hh), i, o0 - 1, o1 + 1, "headline",
                              mode="settle"))

    # ---- setup phrase above the pair, leader lines to both nuclei -----------------------
    s0, s1 = first("setup"), last("setup")
    p_end = first("process") + 8
    rng = list(range(s0, p_end))
    words, w, h = layout_words(T["setup"].format(**vals), LS, "center")
    mid = smooth(nuc_px[rng].mean(axis=1))
    ang, dist, bad = place(mid, nuc_px[rng], w, h, safe, prefer=("up",), dists=(150, 200, 260))
    for j, i in enumerate(rng):
        b = ensure_clear(clamp_box(box_at(mid[j], ang, dist, w, h), safe), nuc_px[i], safe)
        ops[i].append(text_op(T["setup"].format(**vals), LS, b, i, s0 + 2, p_end, "label", align="center",
                              stagger=2))
        a = env(i, s0 + 6, p_end)
        for n in nuc_px[i]:
            ln = leader(n, b, gap=46)
            if ln:
                ops[i].append({"type": "line", "pts": ln, "alpha": 0.55 * a, "width": 2})

    # ---- measuring line + live distance, locking on an event ---------------------------
    def measure_block(fr_start, fr_lock, fr_end, lock_text):
        rng = list(range(fr_start, fr_end))
        mid = smooth(nuc_px[rng].mean(axis=1))
        sample = f"{sep.max():.1f} kpc apart"
        wl = max(layout_words(sample, LS)[1], layout_words(lock_text, LS)[1])
        hl = layout_words(lock_text, LS)[2]
        ang, dist, bad = place(mid, nuc_px[rng], wl, hl, safe, prefer=("up-right", "up", "up-left"))
        for j, i in enumerate(rng):
            k = idx[frames[i]["step"]]
            a = env(i, fr_start, fr_end)
            al = a * (1.0 - ease((i - fr_lock + 1) / 8)) if i >= fr_lock else a
            pa, pb = nuc_px[i]
            d = np.linalg.norm(pb - pa)
            if d > 70 and al > 0.01:
                u = (pb - pa) / d
                ops[i].append({"type": "line", "pts": [(pa + u * 30).tolist(), (pb - u * 30).tolist()],
                               "alpha": 0.6 * al, "width": 2})
            if al > 0.01:
                for p in (pa, pb):
                    ops[i].append({"type": "ring", "c": p.tolist(), "r": 20, "alpha": 0.55 * al, "width": 2})
            b = ensure_clear(clamp_box(box_at(mid[j], ang, dist, wl, hl), safe), nuc_px[i], safe)
            if i < fr_lock:
                txt = f"{sep[k]:.1f} kpc apart"
                live[i]["separation"] = txt
                ops[i].append(text_op(txt, LS, b, i, fr_start, fr_end, "label", mode="static", tnum=True))
            else:
                ops[i].append(text_op(lock_text, LS, b, i, fr_start, fr_end, "label", mode="static",
                                      pulse_at=fr_lock))
            ln = leader(mid[j], b, gap=10)
            if ln:
                ops[i].append({"type": "line", "pts": ln, "alpha": 0.45 * a, "width": 1})

    cp = {c["key"]: c for c in callouts}
    proc0 = first("process")
    fps = int(cfg.get("fps", 30))
    hold = int(round(1.5 * fps))
    measure_block(proc0, cp["first_pass"]["start"], cp["first_pass"]["start"] + hold, cp["first_pass"]["text"])

    # ---- tail ruler ----------------------------------------------------------------------
    tkey = "tails_longest" if "tails_longest" in cp else "first_apocentre"
    g = int(np.argmax(metrics[tkey]["tail_reach_kpc_per_galaxy"]))
    reach = np.array(ser["tail_reach_a" if g == 0 else "tail_reach_b"])
    tdir = np.array(ser["tail_dir_a" if g == 0 else "tail_dir_b"])
    nucg = na if g == 0 else nb
    r_on = float(A.get("ruler_from_kpc", 45.0))
    t_lock = cp[tkey]["start"]
    r_start = next(i for i in range(cp["first_pass"]["start"] + hold, t_lock)
                   if reach[idx[frames[i]["step"]]] >= r_on)
    r_end = t_lock + int(round(float(A.get("tail_hold_s", 1.2)) * fps))
    rng = list(range(r_start, r_end))
    tips = []
    reach_lock = reach[idx[frames[t_lock]["step"]]]
    dir_lock = tdir[idx[frames[t_lock]["step"]]]
    for i in rng:
        k = idx[frames[i]["step"]]
        # after the lock the ruler shows the locked measurement (length and direction at the
        # lock snapshot), carried with the nucleus: once the nuclei close in the own-star
        # direction estimate flips to the other side and would swing the ruler.
        tip3 = nucg[k] + (tdir[k] * reach[k] if i < t_lock else dir_lock * reach_lock)
        px, py, _ = cams[i].project(np.array([nucg[k], tip3]))
        tips.append([[px[0], py[0]], [px[1], py[1]]])
    tips = smooth(np.array(tips), 2.5)
    lock_text = cp[tkey]["text"]
    wl = max(layout_words("tail 199 kpc", LS)[1], layout_words(lock_text, LS)[1])
    hl = layout_words(lock_text, LS)[2]
    ang, dist, bad = place(tips[:, 1], nuc_px[rng], wl, hl, safe, dists=(40, 80, 130, 200))
    for j, i in enumerate(rng):
        k = idx[frames[i]["step"]]
        a = env(i, r_start, r_end, 8)
        p0, p1 = tips[j]
        v = p1 - p0
        L = np.linalg.norm(v)
        grow = ease((i - r_start + 1) / 10)
        if L > 40:
            u = v / L
            q0 = p0 + u * 28
            q1 = q0 + (p1 - q0) * grow
            ops[i].append({"type": "line", "pts": [q0.tolist(), q1.tolist()], "alpha": 0.9 * a,
                           "width": 3, "dash": (14, 8)})
            nrm = np.array([-u[1], u[0]]) * 12
            ops[i].append({"type": "line", "pts": [(q1 - nrm).tolist(), (q1 + nrm).tolist()],
                           "alpha": 0.95 * a * grow, "width": 3})
        b = ensure_clear(clamp_box(box_at(p1, ang, dist, wl, hl), safe), nuc_px[i], safe)
        if i < t_lock:
            txt = f"tail {reach[k]:.0f} kpc"
            live[i]["tail"] = txt
            ops[i].append(text_op(txt, LS, b, i, r_start, r_end, "label", mode="static", tnum=True))
        else:
            ops[i].append(text_op(lock_text, LS, b, i, r_start, r_end, "label", mode="static", pulse_at=t_lock))

    # ---- the nuclei close in and merge -------------------------------------------------
    m_lock = cp["nuclei_merge"]["start"]
    t2 = (metrics["second_pass"] or {}).get("time_gyr", 0.0)
    m_start = next((i for i in range(r_end + 1, m_lock)
                    if frames[i]["time_gyr"] >= t2 - float(A.get("merge_lead_gyr", 0.12))), r_end + 1)
    measure_block(m_start, m_lock, min(m_lock + hold, last("process") + 1), cp["nuclei_merge"]["text"])

    # ---- result: 30 kpc ring, result phrase, flung-out label ---------------------------
    r0, r1 = first("result"), last("result")
    e0, e1 = first("endcard"), last("endcard")
    k_end = idx[frames[r0]["step"]]
    cen3 = (na[k_end] + nb[k_end]) / 2
    rr = metrics["flung_out"]["radius_kpc"]
    rings = []
    for i in range(r0, e1 + 1):
        c = cams[i]
        px, py, z = c.project(np.array([cen3]))
        rings.append([px[0], py[0], rr * c.f / z[0]])
    rings = np.array(rings)
    phr = T["result_1"].format(**vals)
    words, w1, h1 = layout_words(phr, RS)
    lab = T["result_2"].format(**vals)
    words2, w2, h2 = layout_words(lab, LS)
    rng = list(range(r0, e0))
    ring_pts = lambda j, ang: rings[j, :2] + rings[j, 2] * np.array([np.cos(np.radians(ang)), np.sin(np.radians(ang))])
    for j, i in enumerate(range(r0, e1 + 1)):
        a_ring = env(i, r0 + 2, e1 + 1, 8) * (0.7 if i >= e0 else 1.0)
        sweep = ease((i - r0 - 2) / 18)
        ops[i].append({"type": "ring", "c": rings[j, :2].tolist(), "r": float(rings[j, 2]), "alpha": 0.55 * a_ring,
                       "width": 2, "dash": (12, 9), "sweep": sweep})
    # phrase at the top left, flung-out label pinned to the ring where it fits best
    b1 = np.array([M, M + 10, M + w1, M + 10 + h1])
    best = None
    for pa in (90, 60, 120, -30, -150, 0, 180, -90):
        bad = 0
        for j, i in enumerate(rng):
            b2 = box_at(ring_pts(j, pa), pa, 26, w2, h2)
            out = b2[0] < safe[0] or b2[2] > safe[1] or b2[1] < safe[2] or b2[3] > safe[3]
            hit_title = not (b2[2] < b1[0] or b2[0] > b1[2] or b2[3] < b1[1] - 10 or b2[1] > b1[3] + 10)
            bad += int(out) + int(hit_title)
        if best is None or bad < best[0]:
            best = (bad, pa)
    pa = best[1]
    for j, i in enumerate(rng):
        ops[i].append(text_op(phr, RS, b1, i, r0 + 4, e0, "title", stagger=3))
        pin = ring_pts(j, pa)
        b2 = ensure_clear(clamp_box(box_at(pin, pa, 26, w2, h2), safe), nuc_px[i], safe)
        ops[i].append(text_op(lab, LS, b2, i, r0 + 22, e0, "label", stagger=3))
        ln = leader(pin, b2, gap=4)
        if ln:
            ops[i].append({"type": "line", "pts": ln, "alpha": 0.6 * env(i, r0 + 24, e0), "width": 2})
            ops[i].append({"type": "dot", "c": pin.tolist(), "r": 5, "alpha": 0.9 * env(i, r0 + 24, e0)})

    # ---- end card ------------------------------------------------------------------------
    t1, wt, ht = layout_words(T["end_1"].format(**vals), RS, "center")
    t2_, ws, hs = layout_words(T["end_2"].format(**vals), LS, "center")
    for i in range(e0, e1 + 1):
        bt = np.array([(W - wt) / 2, M + 30, (W + wt) / 2, M + 30 + ht])
        bs = np.array([(W - ws) / 2, M + 30 + ht + 26, (W + ws) / 2, M + 56 + ht + hs])
        ops[i].append(text_op(T["end_1"].format(**vals), RS, bt, i, e0 + 1, e1 + 8, "title", align="center",
                              stagger=2))
        ops[i].append(text_op(T["end_2"].format(**vals), LS, bs, i, e0 + 5, e1 + 8, "label", align="center",
                              stagger=2))

    # ---- clock + timeline with event ticks -----------------------------------------------
    ticks = [c["event_gyr"] / t_end for c in callouts]
    for i, f in enumerate(frames):
        if f["segment"] == "opener":
            continue
        a = ease((i - first("setup") + 1) / 6) if f["segment"] == "setup" else 1.0
        t = f["time_gyr"]
        ops[i].append({"type": "clock", "text": T["clock"].format(t=t), "size": CS, "x": M, "base": clock_base,
                       "alpha": a})
        ops[i].append({"type": "timeline", "x0": M, "x1": W - M, "y": bar_y, "h": 6, "p": t / t_end,
                       "ticks": ticks, "alpha": a})
    for i, f in enumerate(frames):
        for o in ops[i]:
            if o["type"] == "text":
                o["safe"] = list(safe)          # a pulsing label must stay inside the margins
        f["ops"] = ops[i]
        f["nuclei_px"] = nuc_px[i].tolist()
    return live


# ----------------------------------------------------------------------------- drawing
def _dashed(d, pts, fill, width, dash):
    (x0, y0), (x1, y1) = pts
    L = float(np.hypot(x1 - x0, y1 - y0))
    if L < 1:
        return
    on, off = dash
    s = 0.0
    while s < L:
        e = min(s + on, L)
        d.line([(x0 + (x1 - x0) * s / L, y0 + (y1 - y0) * s / L), (x0 + (x1 - x0) * e / L, y0 + (y1 - y0) * e / L)],
               fill=fill, width=width)
        s += on + off


def draw(im, ops):
    """Draw ops onto a PIL RGB image; return (image, text boxes [kind, x0, y0, x1, y1])."""
    layer = Image.new("RGBA", im.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    boxes = []
    for op in ops:
        t = op["type"]
        if t == "line":
            a = int(255 * op["alpha"])
            if a <= 0:
                continue
            if op.get("dash"):
                _dashed(d, op["pts"], WHITE + (a,), op["width"], op["dash"])
            else:
                d.line([tuple(p) for p in op["pts"]], fill=WHITE + (a,), width=op["width"])
        elif t == "ring":
            a = int(255 * op["alpha"])
            if a <= 0:
                continue
            cx, cy = op["c"]
            r = op["r"]
            sweep = op.get("sweep", 1.0)
            if op.get("dash"):
                on, off = op["dash"]
                circ = 2 * np.pi * r
                n = max(int(circ / (on + off)), 8)
                step = 360.0 / n
                frac = on / (on + off)
                for k in range(n):
                    s = -90 + k * step
                    if (k + frac) / n > sweep:
                        break
                    d.arc([cx - r, cy - r, cx + r, cy + r], s, s + step * frac, fill=WHITE + (a,), width=op["width"])
            else:
                d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=WHITE + (a,), width=op["width"])
        elif t == "web":
            # one star's force sum: a line to every term, brighter for stronger pulls
            p0 = tuple(op["p0"])
            strong = op.get("strong", 0.45)
            for q, al in sorted(zip(op["pts"], op["alpha"]), key=lambda x: x[1]):
                a = int(255 * al)
                if a > 0:
                    d.line([p0, tuple(q)], fill=WHITE + (a,), width=2 if al >= strong else 1)
        elif t == "dot":
            a = int(255 * op["alpha"])
            cx, cy = op["c"]
            r = op["r"]
            d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=WHITE + (a,))
        elif t == "clock":
            a = int(255 * op["alpha"])
            f = font(op["size"])
            d.text((op["x"], op["base"]), op["text"], font=f, fill=WHITE + (a,), anchor="ls", features=TNUM,
                   stroke_width=3, stroke_fill=(0, 0, 0, a))
            boxes.append(["clock", *d.textbbox((op["x"], op["base"]), op["text"], font=f, anchor="ls", features=TNUM)])
        elif t == "timeline":
            a = int(255 * op["alpha"])
            x0, x1, y, h, p = op["x0"], op["x1"], op["y"], op["h"], op["p"]
            d.rectangle([x0, y, x1, y + h], fill=(60, 60, 60, a))
            xp = x0 + (x1 - x0) * min(max(p, 0), 1)
            d.rectangle([x0, y, xp, y + h], fill=WHITE + (a,))
            for tk in op["ticks"]:
                xt = x0 + (x1 - x0) * tk
                lit = p >= tk
                col = WHITE if lit else GREY
                d.rectangle([xt - 2, y - 9, xt + 2, y + h + 9], fill=col + (a,))
            boxes.append(["bar", float(x0), float(y - 9), float(x1), float(y + h + 9)])
        elif t == "text":
            _draw_text(d, op, boxes)
    out = Image.alpha_composite(im.convert("RGBA"), layer).convert("RGB")
    return out, [[b[0], *[float(v) for v in b[1:]]] for b in boxes]


def _draw_text(d, op, boxes):
    fr, s0, s1 = op["frame"], op["start"], op["end"]
    size = op["size"]
    ox = oy = 0.0
    if op.get("pulse_at") is not None and fr >= op["pulse_at"]:
        # lock emphasis: the label pops 14 % larger and settles back (about its centre)
        sc = 1.0 + 0.14 * (1.0 - ease((fr - op["pulse_at"]) / 9))
        size = int(round(op["size"] * sc))
        ox = -(sc - 1.0) * op["w"] / 2
        oy = -(sc - 1.0) * op["h"] / 2
    feats = TNUM if op.get("tnum") else None
    words, W, H = layout_words(op["text"], size, op["align"], tnum=op.get("tnum", False))
    f = font(size)
    if op.get("safe") is not None:                   # keep the scaled block inside the safe area
        x0s, x1s, y0s, y1s = op["safe"]
        bx0 = op["x"] + ox
        by0 = op["y"] + oy
        ox += max(x0s - bx0, 0) - max(bx0 + W - x1s, 0)
        oy += max(y0s - by0, 0) - max(by0 + H - y1s, 0)
    out_a = ease((s1 - fr) / 6)
    drawn = False
    bx = [1e9, 1e9, -1e9, -1e9]
    for k, w in enumerate(words):
        if op["mode"] == "static":
            a, dy = min(ease((fr - s0 + 1) / 6), out_a), 0.0
        elif op["mode"] == "settle":
            e = ease((fr - s0 - k * 2) / 14)
            a, dy = out_a, (1 - e) * 12           # fully visible from the first frame
        else:
            e = ease((fr - s0 - k * op["stagger"]) / op["dur"])
            a, dy = min(e, out_a), (1 - e) * 14
        if a <= 0.01:
            continue
        A = int(255 * a)
        x = op["x"] + ox + w["x"]
        y = op["y"] + oy + w["base"] + dy
        d.text((x, y), w["w"], font=f, fill=WHITE + (A,), anchor="ls", features=feats,
               stroke_width=3, stroke_fill=(0, 0, 0, A))
        b = d.textbbox((x, y), w["w"], font=f, anchor="ls", features=feats)
        bx = [min(bx[0], b[0]), min(bx[1], b[1]), max(bx[2], b[2]), max(bx[3], b[3])]
        if w.get("sup"):
            fs = font(round(size * SUP_SCALE))
            xs, ys = x + w["bw"], y - SUP_RISE * size
            d.text((xs, ys), w["sup"], font=fs, fill=WHITE + (A,), anchor="ls", features=feats,
                   stroke_width=2, stroke_fill=(0, 0, 0, A))
            b = d.textbbox((xs, ys), w["sup"], font=fs, anchor="ls", features=feats)
            bx = [min(bx[0], b[0]), min(bx[1], b[1]), max(bx[2], b[2]), max(bx[3], b[3])]
        drawn = True
    if drawn:
        boxes.append([op["kind"], *bx])
