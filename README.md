# Wardrobe

Self-hosted web app to catalogue the clothes you own and visualize outfits.

## Styling

Choose a profile, add clothing photos, then tap a piece to put it in the preview. Tap again to remove it.
A one-piece replaces the top and bottom. Save the look and open it from Saved looks to edit it or try it on.
Use the magnifier on the rail or tap a picture in the look, review or editor to zoom.
Pinch, scroll or use the plus and minus buttons, then drag to pan. Tap the percentage to reset.
The look matches garments by visible edges and waist width. These proportions are approximate.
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

1. Download `/worker.zip` from your Wardrobe server to get its [matching worker](tools/worker/README.md). Extract the archive into the worker folder on the desktop and run `setup.bat`, then `run.bat`.
2. Select **Add item**, take a photo, choose several files or drop photos onto the page. Analysis starts immediately. The worker detects clothing on people or separates objects photographed on their own.
3. **Review photos** shows one editable form per detected piece. Check the cutout, name, category, color and season. Uncheck unwanted objects. **Save selected** adds the checked pieces together without queuing a second pass.
4. You can close the dialog and come back from the worker bar. Drafts persist on the server until approved or discarded. Unsaved form edits last only in the current page. **Discard** removes the entire draft for that photo.
5. If detection misses a single garment, use **Add as one item** and specify its category. The worker checks for a person automatically. This option also works offline, with cutouts queued for later. Open **Clothes** to edit details or retry processing.

The worker bar stays at the bottom, including inside dialogs, and refreshes every 2.5 seconds. ETA is approximate, based on a single worker, and excludes idle polling and first-time downloads.
Keep overlapping garments separate where possible. The models cannot reconstruct covered fabric or reliably distinguish every layer. Each import is limited to 12 proposals. For previously saved photos, use **Retry cutout** for the selected category or upload again to split into multiple items.

## Garment length and scale

In **Review photos** or **Clothes**, check the garment type, length and pattern.
Choosing **Skirt** sets the category to **Bottom**. Choose mini, knee, midi or maxi.
For more accurate relative scale, enter the actual length in centimetres from waistband
to hem for bottoms or shoulder to hem for dresses and tops. This optional measurement
takes priority in Styling. The worker never guesses centimetres from an uncalibrated photo.
The preview uses approximate lengths for hem labels, keeps the shoes near ankle level
and preserves the image aspect ratio. It is not a prediction of fit.

Saving corrections queues a replacement from the original cutout. Choose **Redo cutout**
only if the mask itself needs to change. New and previous items can be edited without
uploading the photo again.

## AI product photos

Update the server and the complete [Windows worker](tools/worker/README.md) together.
On a compatible NVIDIA desktop, run the unified `setup.bat` once. Start `run.bat` and check for **AI flat lays online**. This optional model
runs on the worker. The server alone cannot generate a flat lay.

For each top, bottom, one-piece or outerwear item the worker uses the original cutout
as a visual reference for FLUX.2 Klein 4B. It requests a straight, evenly lit flat lay
and extracts a new transparent silhouette from that image. Shoes and accessories retain
their original cutouts. A failed edit leaves the original available for approval.
Each garment adds a generation step, so the first batch estimate may be low.

In **Review photos**, choose **Compare & export** to check **AI flat lay** against
**Original**, then use **Use finish** and **Save selected**. The model guesses hidden
details and may change proportions, patterns, lettering or color. Both versions remain
available under **Clothes**. For an older item, open it and choose **Regenerate AI flat lay**.
Regenerating replaces the previous generated version on success. Virtual try-on continues
to use the original source. Existing Studio and Pressed selections remain available
on previously edited items.

Export a centered **1200 × 1500** PNG on white with a soft shadow or a transparent
PNG at cutout resolution. The server frames the chosen version without running diffusion.

## Development

    pip install -r requirements.txt pytest numpy scipy scikit-image
    python -m pytest
    WARDROBE_DATA=./data uvicorn app.main:app --reload

`tools/worker` is the Windows worker. `tools/tryon-test` is a separate Windows kit for checking try-on quality on a GPU.

There is no login: use it only on a trusted network.

The optional Styling browser test runs with `pip install playwright` and `playwright install chromium`
before `python -m pytest`. Alternatively set `CHROMIUM_PATH` to an installed executable.
Weather requests are mocked in this test.
