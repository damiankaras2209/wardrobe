# Wardrobe desktop worker (Windows)

Runs on the desktop with the GPU. It collects jobs from the Wardrobe server and uploads results.
Today it removes the background from new clothing photos. Try-on renders will be added to this same program.

1. Install [Python 3.12](https://www.python.org/downloads/) if missing.
2. Double-click `setup.bat` (one time).
3. Double-click `run.bat`. The first time it asks for the server address, for example
   `http://192.168.1.50:8080`, and remembers it in `server.txt`. The first photo also downloads
   the model (about 170 MB).
4. Leave the window open. Add clothes in the web app; cutouts appear within seconds.

Close the window whenever you like; waiting jobs stay queued. To start it with Windows, press
Win+R, run `shell:startup`, and put a shortcut to `run.bat` there.

GPU speed-up needs the NVIDIA CUDA 12 runtime and cuDNN 9 installed. Without them it runs on the CPU, which works but is slower.
Use `run.bat --model u2net` to try a different model.
