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
- [ ] metrics on full run -> stills of all sections -> full render -> checks -> deliverables + note
## Observations
- 2026-12-01 stills before rendering caught an orphaned headline line ("laptop.") and an undersized opener
## Handoff
