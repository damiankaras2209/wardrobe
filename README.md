# Wardrobe

Self-hosted web app to catalogue the clothes you own and visualize outfits.

**Status:** deployment skeleton only. The container serves a placeholder page.

## Install

Requires Docker with the Compose plugin. Cloning the repository is not necessary.

1. Copy `docker-compose.yml` into an empty folder on the server.
2. Run `docker compose up -d --build`.
3. Open `http://<server>:8080`.

To change the port or branch, copy `.env.example` to `.env` next to it and edit.

## Update

    docker compose up -d --build

This rebuilds from the latest commit on `WARDROBE_REF`. Changes to
`docker-compose.yml` itself must be copied to the server by hand.

## Data

Everything persistent goes in the `wardrobe_wardrobe-data` volume, mounted at `/data`.
`docker compose down` keeps it; `docker compose down -v` deletes it.
