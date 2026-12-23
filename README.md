# Wardrobe

Self-hosted web app to catalogue the clothes you own and visualize outfits.

## Styling

Choose a profile, add clothing photos, then tap a piece to put it in the preview. Tap again to remove it.
A one-piece replaces the top and bottom. Save the look and open it from Saved looks to edit it or try it on.
Use Clothes to manage individual items. Drafts reset when you switch profiles.

Set city is optional. The browser sends the city search and selected coordinates to Open-Meteo,
stores the chosen city locally across profiles, and refreshes the weather every 30 minutes.
Open the weather panel and select Turn off to clear it. The clock uses device time.
Suggestions use the clothes in your profile, favor matching season tags and include outerwear
when available below 14 °C or at a daily rain probability of at least 50%.
Without weather, suggestions use a random combination. No calendar or smart home setup is required.

## Install

Requires Docker with the Compose plugin. Cloning the repository is not necessary.

1. Copy `docker-compose.yml` into an empty folder on the server.
2. Run `docker compose up -d --build`.
3. Open `http://<server>:8080`, create a profile, and add your first item.

To change the port or branch, copy `.env.example` to `.env` next to it and edit.

## Update

    docker compose up -d --build

This rebuilds from the latest commit on `WARDROBE_REF`. Changes to
`docker-compose.yml` itself must be copied to the server by hand.

## Data

Everything persistent goes in the `wardrobe_wardrobe-data` volume, mounted at `/data` (database and photos).
`docker compose down` keeps it; `docker compose down -v` deletes it.

## Turning photos into wardrobe items

1. Update both the server and [worker directory](tools/worker/README.md) from the same branch. Run `setup.bat` and `run.bat` on the desktop.
2. Select **Add item**, take a photo, choose several files or drop photos onto the page. Analysis starts immediately. The worker detects clothing on people or separates objects photographed on their own.
3. **Review photos** shows one editable form per detected piece. Check the cutout, name, category, color and season. Uncheck unwanted objects. **Save selected** adds the checked pieces together without queuing a second pass.
4. You can close the dialog and come back from the worker bar. Drafts persist on the server until approved or discarded. Unsaved form edits last only in the current page. **Discard** removes the entire draft for that photo.
5. For a missed item, use **Select manually** to target one garment instead of the automatic results. After saving, open **Clothes** to adjust the crop or reprocess. Manual entry also works with the worker offline, with cutouts queued for later.

The worker bar refreshes every 2.5 seconds. ETA is approximate, based on a single worker, and excludes idle polling and first-time downloads.
Keep overlapping garments separate where possible. The models cannot reconstruct covered fabric or reliably distinguish every layer. Each import is limited to 12 proposals. For previously saved photos, use **Retry cutout** for the selected category or upload again to split into multiple items.

## Product photos

In **Review photos** or by editing a saved item in **Clothes**, select **Compare & export**.
Compare the same framing side by side. **Studio** gently evens out wrinkle shadows,
**Pressed** gives a stronger effect, and **Original** restores the untouched cutout.
Select **Use finish**, then save the form to keep your choice. New clothing defaults
to Studio. Existing items, shoes and accessories start on Original.

Download a centered **1200 × 1500** PNG on white with a soft shadow, or a transparent
PNG at cutout resolution. The server renders these locally on demand. Switching finishes
requires no worker job or new model and leaves the source used for virtual try-on intact.
Smoothing adjusts shading only. Check patterns and pleats before saving. For crossed
sleeves or deep folds, lay the garment flat and retake the photo.

## Development

    pip install -r requirements.txt pytest numpy scipy scikit-image
    python -m pytest
    WARDROBE_DATA=./data uvicorn app.main:app --reload

`tools/worker` is the Windows worker. `tools/tryon-test` is a separate Windows kit for checking try-on quality on a GPU.

There is no login: use it only on a trusted network.

The optional Styling browser test runs with `pip install playwright` and `playwright install chromium`
before `python -m pytest`. Alternatively set `CHROMIUM_PATH` to an installed executable.
Weather requests are mocked in this test.
