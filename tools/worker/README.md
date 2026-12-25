# Wardrobe desktop worker (Windows)

Runs on the desktop. CPU works for cutouts. It collects jobs from the Wardrobe server and uploads results.
It removes the background from new clothing photos and, if you add the try-on model, renders outfits on your photo.

## Install or upgrade

1. Stop the worker with Ctrl+C. Use **Download matching worker** in the status bar or
   open `/worker.zip` on your Wardrobe server. Extract the files directly into the existing
   worker folder, replacing the scripts. Alternatively copy `tools/worker` from the exact server revision.
   Keep `server.txt`, `weights`, the FASHN checkout and model caches. The old `.venv`
   is left untouched. If copying over an older installation, ignore the two old
   feature-specific setup scripts.
2. Install 64-bit [Python 3.12](https://www.python.org/downloads/) with the Windows
   launcher (3.10 and 3.11 are also detected). Install Git for Windows for a fresh FASHN checkout.
3. Double-click **setup.bat**. When `nvidia-smi -L` works this installs analysis, FASHN
   try-on and, on GPUs supporting bfloat16, [FLUX.2 Klein 4B](https://huggingface.co/black-forest-labs/FLUX.2-klein-4B)
   reconstruction. Allow tens of GB of free space for packages and weights. Without
   NVIDIA detection it installs CPU analysis only. To select a mode explicitly run
   `setup.bat all` or `setup.bat cpu`. The latter disables try-on and reconstruction.
4. Start **run.bat**. The first run asks for the server address, for example
   `http://192.168.1.50:8080`. Leave the window open to process photos.

## Connected but jobs are waiting

If the console says **Worker ready (cutouts and try-on)**, the older worker can render
outfits but cannot claim automatic photo analysis or cutouts requiring a person mask.
Install the matching archive above. Check that the new startup message includes
**analysis, cutouts** and the same server address you use in your browser.
Queued jobs remain on the server and resume when a compatible worker polls.
You do not need to upload the photos again.

## Garment checks and upgrading

Update both server and worker, then rerun `setup.bat all` to install
[Qwen3-VL-2B-Instruct](https://huggingface.co/Qwen/Qwen3-VL-2B-Instruct) in the editor
environment. Allow several additional GB of disk and RAM. The reader runs locally,
using CPU when GPU memory is limited. The CPU-only installation retains CLIP labels.

Qwen sees the cutout and source context during automatic review. It checks for a
waistband on skirts and a bodice on dresses. The generated item is classified again
without the original image or requested type. Type, estimated hem, known pattern,
color and proportions are checked. For skirts the worker compares length relative
to waistband width so spreading out the hem is allowed. If only that estimate is
uncertain, the original stays selected and **Compare & export** shows the generated
version for review. Choose **Use finish** and save to keep it. A type, hem, pattern
or color mismatch still triggers one stricter retry. Ambiguous source types, missing skirt or dress lengths and repeated
mismatches keep the original for review. These checks are estimates. An incorrect
classification can still occur on both images. Verify the suggestion before saving.

## Local AI flat lays

1. Look for **Flat lays: FLUX.2 Klein 4B** in the log and **AI flat lays online**
   in the app. If multiple workers share the queue, enable reconstruction on each one
   handling photos. Any analysis worker can claim a photo.
2. Upload one garment first. In **Review photos**, check the AI silhouette, logos, pattern
   and color against the original. Use **Original** if details changed. Photos stay on the
   local worker and Wardrobe server. The editor uses cached weights and local pipes.

The worker processes garments sequentially, including for single-item uploads and retries.
It supplies the isolated item on white to the editor, requests a category-specific
front view and diffuse lighting, checks the output with SegFormer for a person and
uses rembg to make a new mask. The person check is heuristic. Shoes and accessories
skip generation. A failed edit logs the reason and keeps the original available.

- `run.bat --reconstruct low --tryon off --device cpu` reserves the GPU for the editor,
  offloading individual layers to RAM. It is slower. In auto mode the worker selects
  sequential offload below 13 GiB of free GPU memory. Smaller GPUs may still run out of memory.
- `run.bat --reconstruct on` forces model-level offload and exits if the model cannot load.
- `run.bat --reconstruct off` runs the standard worker without the editor.
- If setup fails, check driver support, free space and access to Hugging Face, then rerun
  the installer. To retry an existing garment use **Clothes** → **Regenerate AI flat lay**.

## Analysis models

- **SegFormer B2 Clothes** detects body parts and garment masks using the [ONNX conversion](https://huggingface.co/Xenova/segformer_b2_clothes). The first analysis downloads about 105 MiB.
- **IS-Net** via rembg removes the background on flat lays. Separate visible objects become separate proposals. Two trouser legs and pairs of shoes on a person are grouped when their geometry matches.
- **[CLIP ViT-B/32](https://huggingface.co/Xenova/clip-vit-base-patch32)** uses quantized ONNX models on CPU (about 149 MiB combined) to suggest garment type and season. The worker compares both a full silhouette and a detail view. Close seasonal scores default to all seasons. It estimates color from the visible garment pixels using a Lab palette.
- Weights for automatic analysis are downloaded to `U2NET_HOME` (default `~/.u2net`) on demand and verified by checksum. The worker sends no photos to the model host. If downloading fails, restore access to Hugging Face and click **Retry**.
- A jacket and a shirt beneath it can share one mask. Overlaps, shadows, partial body crops, multiple people and small accessories can cause missing or extra proposals. Review the suggestions, or use **Add as one item** for a single item.

## Try-on

How try-on works: for each outfit the worker dresses your photo one garment at a time, top first, then bottoms
(or a dress alone). The FASHN model only knows tops, bottoms and one-pieces, so shoes and accessories are never sent to
it: the app shows them beside the render instead. A jacket is used as the top only when the outfit has no other top.
Set every item's category correctly, because the model dresses whatever it is given as that category.
If your old clothes still show through, tick "Old clothes still visible? Render with masking" in the outfit and render again
(this turns off FASHN's `segmentation_free` mode, as their documentation suggests). A render takes about
20 to 40 seconds on an RTX 3080 Ti. For best results use items photographed on their own and a plain,
full-body photo of yourself.

Close the window whenever you like; waiting jobs stay queued. To start it with Windows, press
Win+R, run `shell:startup`, and put a shortcut to `run.bat` there.

## Windows acceleration

The GPU worker runs in `.venv-gpu`. ONNX Runtime GPU 1.26 and FASHN use the
same PyTorch CUDA 12.8 and cuDNN 9 libraries. PyTorch loads first, following the
[ONNX Runtime guidance](https://onnxruntime.ai/docs/execution-providers/CUDA-ExecutionProvider.html#compatibility-with-pytorch).
Avoid copying individual DLLs or adding separate NVIDIA pip packages to that environment.
The editor runs in `.venv-reconstruct` with its own DLL path. CPU mode uses `.venv-cpu`.

Setup and startup run a Torch convolution and a test image through both SegFormer and
IS-Net. Look for **Conv OK** and **CUDAExecutionProvider | inference OK**. The first
check downloads both models. To repeat the GPU check independently, run
`.venv-gpu\Scripts\python.exe worker.py --check-gpu`. On failure the check exits with
an error. During normal startup the worker switches analysis to CPU and skips automatic
try-on if GPU initialization fails. Check the NVIDIA driver and rerun `setup.bat all`
or use `setup.bat cpu` for an isolated CPU installation. CLIP always uses CPU.

Use `run.bat --model u2net` to try a different background model, or `--steps 50` for slower, higher-quality try-on renders.
