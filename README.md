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

## Desktop worker (optional)

Background removal and try-on renders run on your GPU desktop, not on the server. See [tools/worker](tools/worker/README.md).
Without it everything else works; new photos and renders just wait in the queue and show "waiting for the desktop worker".

## Development

    pip install -r requirements.txt pytest
    python -m pytest
    WARDROBE_DATA=./data uvicorn app.main:app --reload

`tools/worker` is the Windows worker. `tools/tryon-test` is a separate Windows kit for checking try-on quality on a GPU.

There is no login: use it only on a trusted network.

The optional Styling browser test runs with `pip install playwright` and `playwright install chromium`
before `python -m pytest`. Alternatively set `CHROMIUM_PATH` to an installed executable.
Weather requests are mocked in this test.
