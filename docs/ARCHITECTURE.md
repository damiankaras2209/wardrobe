# Architecture

```
 phone / browser ──HTTP──►  EliteDesk: one Docker container
                              Starlette API + static web UI
                              SQLite + photos in /data
                                   ▲
                                   │ outgoing HTTP only (phase 2)
                         Desktop (RTX 3080 Ti): render worker
                           background removal, try-on renders
```

## Decisions
- **One container, no build step for the UI.** Starlette (the library FastAPI is built on) serves the JSON API
  and plain HTML/JS/CSS. Nothing to compile, so `docker compose up -d --build` stays simple.
- **SQLite + files.** The database is `/data/wardrobe.db`, images are in `/data/files/<profile>/...`.
  Back up the `/data` volume and you have everything. Schema upgrades run automatically (`PRAGMA user_version`).
- **Profiles instead of logins.** Every item and person photo belongs to a profile; the UI has a profile switcher.
  There is no authentication, so run it on a trusted network only.
- **Heavy work stays off the server.** The EliteDesk only stores and serves. GPU jobs (phase 2) are pulled
  by a worker on the desktop, which needs no open ports and can be switched off.
- **Runs as root in the container** so it can write to a volume created by an earlier version. It is a home-lab
  tool with no authentication; do not expose it to the internet.

## Data model
`profiles` → `items` (name, category, color, season, notes, photo, thumb, cutout) and `person_photos`.
Uploads are re-encoded: orientation fixed, longest side at most 2000 px, JPEG, plus a 480 px WebP thumbnail.

## Roadmap
1. **Done:** profiles, wardrobe database, photo upload from phone, web UI.
2. Job queue and desktop worker: background removal for new items (`cutout`).
3. Outfit builder: pick items, see a flat lay immediately.
4. Try-on renders queued to the worker (FASHN VTON 1.5, see `tools/tryon-test`), cached per outfit.
5. Layered outfits (jacket over shirt), shoes and accessories alongside the render, tag suggestions via Ollama.
