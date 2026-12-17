# Current task
Status: building
Request: LinkedIn 4:5 re-cut (1080x1350, 30 fps, 19-22 s, no audio): opener / setup / process / result / end card; every number from the simulation data; checks; deliver mp4 + thumbnail + note.
## Brief
- Original video and its run are lost (user, 2026-12-01); remake from this repo's code.
- New run linkedin_collision_72k: exactly 72,000 star particles (2 x 28,800 disk + 7,200 bulge) + 2 x 25,000 DM; same galaxies/orbit as the 100k preview; 2.2 Gyr; snapshot every 1 Myr.
- Numbers on screen formatted from render/cut_metrics.py output (never typed); brief's 16.7 kpc / 130 kpc / 1.03 Gyr / 8.4 % replaced by measured values.
- Render: render/linkedin_cut.py (look B on pure black, Inter Bold, 68/48 px, 64 px margins), checks: render/check_cut.py.
## Progress
- [x] run started at commit 1b748f6 (~22 min)
- [x] metrics, cut renderer, checker written; framing stills: opener 0.40 Gyr, closer setup
- [x] run (24.9 min, dE 0.09 %); metrics: first pass 16.8 kpc @0.265, tails 101 kpc @0.754 (first apocentre), nuclei merge 1.556 Gyr (<1 kpc for good), 9.7 % beyond 30 kpc @2.2, remnant b/a 0.65 c/a 0.43 V/sigma 0.05
- [x] stills -> auto-framing from snapshots (tails left the frame with hand-set distances); explicit line breaks; stronger closing orbit (end card motion was borderline)
- [x] render + check_cut: ALL PASS; deliverables in output/deliverables (mp4, thumbnail, note, checks)
- [x] v2 (D-09): render/annotate.py; tail metric excludes bridge/captured stars -> callout "tails_longest" 111 kpc @1.188 Gyr (v1's 101 kpc @apocentre included bridge stars; corrected in the note)
- [x] v2 fixes from checks and contact sheets: clamp-aware placement + nucleus clearance, pulse held inside margins, ruler/label frozen at the locked value, measuring line fades after lock, label gap above the clock, faster end-card and setup reveals, ruler direction frozen at lock (the own-star direction flips once the nuclei are < 5 kpc apart)
- [x] v3 (D-10): engine logs force terms per step; re-run linkedin_collision_72k_counts (28.0 min) is bit-identical to the original (2,201 snapshots, 6 checkpoints, energy log); 320,200,691,919 force terms in 2,201 evaluations (~1,190 per particle per step, ~102x fewer than all pairs)
- [x] render/annotate_math.py + config linkedin_4x5_math.yaml; check_cut recomputes every solver number from the run files
- [x] frame cache (output/cache/frames, content-keyed): text-only edits re-use all galaxy frames (user request)
- [x] v3 trimmed per user: no per-star label, no sub-line, no per-step terms, readout = energy error only; context line above the equation; real superscript exponent (34 px)
- [x] force web removed per user ("white lines look bad and are confusing")
- [x] no hard cuts per user: dip to black at 1.5 s, clock eases in/out of the process, camera glides into the result, end card dims over 0.5 s, eased end orbit; check_cut fails any frame change > 3x its neighbours (re-render 6.6 min, 564 frames; largest now 1.8x; all checks pass)
- [x] re-timed per user's table: opener 3.5 s (rotating), approach ~1 s, collision 4.5-16 s unchanged, result 3 s, end card 1.5 s with repo link; equation shown at once; check_cut verifies the link == git remote (render 6.8 min, 603 frames; all checks pass, largest frame change 2.0x)
## Observations
- 2026-12-01 stills before rendering caught an orphaned headline line ("laptop.") and an undersized opener
- 2026-12-01 hand-tuned camera distances let tails leave the frame; computing framing from the data (99.5 % of stars in the safe box) fixed it in one pass
- 2026-12-01 own motion threshold flagged the end card as borderline (median 0.26 vs 0.25) -> stronger orbit (0.40)
- 2026-12-13 container reset lost output/ (snapshots, renders, deliverables) and the venv; user approved re-running the 72k sim (same commit ce04947)
- 2026-12-13 redesign per D-09 (render/annotate.py, render/configs/linkedin_4x5_annotated.yaml)
- 2026-12-13 the contact sheet of lock frames caught the tail label flying 190 px in one frame during its hold: per-frame placement followed a metric (tail direction) that flips during the second passage; the automated checks all passed on that version
- 2026-12-14 first force-web still was unreadable (cell outlines of dark-matter halo nodes filled the frame); weighting each line by its term's pull (m / (r^2 + eps^2)) made the structure legible
- 2026-12-15 the user saw the 16 s cut on playback. Every check had passed: the motion check only looks for stretches that are too static, never too jumpy. A neighbour-ratio check flags the three cuts at 11-22x; normal frames are at most 1.1x
- 2026-12-17 a push-in on the 3.5 s opener is not possible without cropping: the tails grow, so 99.5 % containment needs +25 % distance even at 1 Myr/frame (+47 % at 2). Used an 18 deg camera turn instead (the user's table allowed push-in or rotation)
## Handoff
