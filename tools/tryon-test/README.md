# Try-on quality test (Windows, run on the desktop with the RTX 3080 Ti)

Checks whether the FASHN VTON 1.5 model makes believable pictures of **you** in your clothes,
and how long each takes. Nothing is uploaded anywhere; your photos stay in these folders
(they are git-ignored).

1. Install [Python 3.12](https://www.python.org/downloads/) and [Git](https://git-scm.com) if missing.
2. Double-click `setup.bat` (about 10 GB download, one time).
3. Add photos:
   - `person/`: 1-3 full-body photos of you, standing straight, plain light background, fitted clothes.
   - `garments/tops/`, `garments/bottoms/`: 3-5 items each. Photos of the item worn, or flat on a plain background.
4. Double-click `run.bat`. If the garments are flat on a plain background, run `run.bat --flat-lay`
   in a terminal instead. Add `--outfits` to also try top + bottom together.
5. Look at `results/` and send me: a few of the best and worst images, the render time, and the
   "Peak GPU memory" line.
