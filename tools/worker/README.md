# Wardrobe desktop worker (Windows)

Runs on the desktop with the GPU. It collects jobs from the Wardrobe server and uploads results.
It removes the background from new clothing photos and, if you add the try-on model, renders outfits on your photo.

1. Install [Python 3.12](https://www.python.org/downloads/) if missing.
2. Double-click `setup.bat` (one time).
3. Double-click `run.bat`. The first time it asks for the server address, for example
   `http://192.168.1.50:8080`, and remembers it in `server.txt`. The first photo also downloads
   the model (about 170 MB).
4. Leave the window open. Add clothes in the web app; cutouts appear within seconds.

5. For try-on renders ("Render on me" in the outfit builder), also run `setup-tryon.bat` once (about 10 GB: PyTorch,
   the FASHN VTON model and its weights). `run.bat` then loads it automatically; the window says
   "cutouts and try-on" when it is active. If you already ran the try-on test kit, `run.bat` finds its
   `..\tryon-test\weights` folder and you can skip the weights download.

How try-on works: for each outfit the worker dresses your photo one garment at a time, top first, then bottoms
(or a dress alone). The FASHN model only knows tops, bottoms and one-pieces, so shoes and accessories are never sent to
it: the app shows them beside the render instead. A jacket is used as the top only when the outfit has no other top.
Set every item's category correctly, because the model dresses whatever it is given as that category.
If your old clothes still show through, tick "Old clothes still visible? Render with masking" in the outfit and render again
(this turns off FASHN's `segmentation_free` mode, as their documentation suggests). A render takes about
20 to 40 seconds on an RTX 3080 Ti. For best results use items photographed on their own (the default) and a plain,
full-body photo of yourself.

Close the window whenever you like; waiting jobs stay queued. To start it with Windows, press
Win+R, run `shell:startup`, and put a shortcut to `run.bat` there.

The GPU is used through PyTorch's own CUDA 12 libraries, so no separate CUDA install is needed. If the window shows an
error like `cublasLt64_13.dll which is missing`, the wrong onnxruntime is installed (1.27 and newer are built for
CUDA 13). Everything still works on the CPU, but to fix it, in this folder run:

    .venv\Scripts\activate
    pip uninstall -y onnxruntime onnxruntime-gpu
    pip install "onnxruntime-gpu<1.27"

When it works the window prints `Running on: CUDAExecutionProvider`.
Use `run.bat --model u2net` to try a different background model, `--steps 50` for slower, higher-quality renders,
or `--tryon off` to do background removal only.
