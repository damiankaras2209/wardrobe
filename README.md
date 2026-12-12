# Wardrobe

Self-hosted web app to catalogue the clothes you own and visualize outfits.

**Status:** working: profiles (one wardrobe per person), a clothing database, photo upload (camera, file
picker or drag and drop onto the page), and a web interface. You can put items together into saved outfits with a flat-lay preview, and render them on a photo of yourself. A
Windows worker on a GPU desktop removes backgrounds and does the try-on renders. Outfit building and try-on rendering are next, see
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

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
