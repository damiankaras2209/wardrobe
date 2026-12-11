# Wardrobe

Self-hosted web app to catalogue the clothes you own and visualize outfits.

**Status:** deployment skeleton only. The container serves a placeholder page.

## Install

Requires Docker with the Compose plugin. Cloning the repository is not necessary.

1. Copy `docker-compose.yml` and `.env.example` into an empty folder on the server.
2. Rename `.env.example` to `.env`.
3. Create a [fine-grained token](https://github.com/settings/personal-access-tokens/new)
   limited to this repository with **Contents: Read-only**, and put it in `.env`.
4. Run `docker compose up -d --build`.
5. Open `http://<server>:8080`.

## Update

    docker compose up -d --build

This rebuilds from the latest commit on `WARDROBE_REF`. Changes to
`docker-compose.yml` itself must be copied to the server by hand.

## Data

Everything persistent goes in the `wardrobe_wardrobe-data` volume, mounted at `/data`.
`docker compose down` keeps it; `docker compose down -v` deletes it.
