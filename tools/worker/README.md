# Wardrobe desktop worker (Windows)

Runs on the desktop. CPU works for cutouts. It collects jobs from the Wardrobe server and uploads results.
It removes the background from new clothing photos and, if you add the try-on model, renders outfits on your photo.

1. Install [Python 3.12](https://www.python.org/downloads/) if missing.
2. Double-click `setup.bat` (one time).
3. Double-click `run.bat`. The first time it asks for the server address, for example
   `http://192.168.1.50:8080`, and remembers it in `server.txt`. Startup downloads the background model (about 170 MiB) once.
4. Leave the window open. Add clothes in the web app; the window logs each job and any errors.

5. For try-on renders ("Render on me" in the outfit builder), also run `setup-tryon.bat` once (about 10 GB: PyTorch,
   the FASHN VTON model and its weights). `run.bat` then loads it automatically; the window says
   "analysis, cutouts and try-on" when it is active. If you already ran the try-on test kit, `run.bat` finds its
   `..\tryon-test\weights` folder and you can skip the weights download.

## Local AI flat lays

1. Update the server first. Stop the worker and copy this entire folder, including
   `reconstruct.py`. Complete `setup.bat` if you have not set up the base worker.
2. On an NVIDIA desktop with CUDA and bfloat16 support, run `setup-reconstruction.bat`
   once. This installs PyTorch and Diffusers in a separate `.venv-reconstruct` and
   downloads [FLUX.2 Klein 4B](https://huggingface.co/black-forest-labs/FLUX.2-klein-4B)
   into the Hugging Face cache. Allow tens of GB of free disk space and enough system RAM
   for CPU offloading. The installer loads the weights and checks CUDA before enabling it.
3. Start `run.bat`. Look for **Flat lays: FLUX.2 Klein 4B** in the log and **AI flat lays online**
   in the app. If multiple workers share the queue, enable reconstruction on each one
   handling photos. Any analysis worker can claim a photo.
4. Upload one garment first. In **Review photos**, check the AI silhouette, logos, pattern
   and color against the original. Use **Original** if details changed. Photos stay on the
   local worker and Wardrobe server. The editor uses cached weights and local pipes.

The worker processes garments sequentially, including for manual cutouts and retries.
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
  the installer. To retry an existing garment use **Clothes** → **Retry cutout + flat lay**.

## Updating and troubleshooting

Stop the worker, copy the complete `tools/worker` directory from the server branch, including `analysis_engine.py`, and rerun `setup.bat`. Keep `server.txt`, the existing model cache and any try-on weights. Older workers cannot claim automatic analysis jobs. Use `run.bat --tryon off` for analysis and cutouts without FASHN.

The base worker uses `.venv\Scripts\python.exe`. The optional editor uses its own `.venv-reconstruct`. Both isolate their Python packages. The NVIDIA driver belongs to Windows. Model files are stored separately and survive environment recreation. The worker prints its interpreter path, actual ONNX provider, job ID, model stage, detected items and duration.

- **SegFormer B2 Clothes** detects body parts and garment masks using the [ONNX conversion](https://huggingface.co/Xenova/segformer_b2_clothes). The first analysis downloads about 105 MiB.
- **IS-Net** via rembg removes the background on flat lays. Separate visible objects become separate proposals. Two trouser legs and pairs of shoes on a person are grouped when their geometry matches.
- **[CLIP ViT-B/32](https://huggingface.co/Xenova/clip-vit-base-patch32)** uses quantized ONNX models on CPU (about 149 MiB combined) to suggest garment type and season. The worker compares both a full silhouette and a detail view. Close seasonal scores default to all seasons. It estimates color from the visible garment pixels using a Lab palette.
- Weights for automatic analysis are downloaded to `U2NET_HOME` (default `~/.u2net`) on demand and verified by checksum. The worker sends no photos to the model host. If downloading fails, restore access to Hugging Face and click **Retry**.
- A jacket and a shirt beneath it can share one mask. Overlaps, shadows, partial body crops, multiple people and small accessories can cause missing or extra proposals. Review the suggestions, or use **Select manually** for a single item.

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

With a working `nvidia-smi -L`, `setup.bat` requests ONNX Runtime GPU 1.26 and CUDA 12, cuBLAS and cuDNN 9 libraries via pip, following the [ONNX Runtime installation guidance](https://onnxruntime.ai/docs/execution-providers/CUDA-ExecutionProvider.html#preload-dlls).
The worker checks the driver and DLLs before creating ONNX sessions and selects CPU if the checks fail. Look for `CUDAExecutionProvider` beside IS-Net and SegFormer in the log to confirm acceleration. CLIP stays on CPU.
If `nvidia-smi` is unavailable, the installer selects CPU. Use `setup.bat cpu` to install CPU-only ONNX Runtime explicitly, or `run.bat --device cpu --tryon off` to use CPU for analysis in an existing environment.

Use `run.bat --model u2net` to try a different background model, or `--steps 50` for slower, higher-quality try-on renders.
