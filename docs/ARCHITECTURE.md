# Architecture

```
 phone / browser ──HTTP──►  EliteDesk: one Docker container
                              Starlette API + static web UI
                              SQLite + photos in /data
                                   ▲
                                   │ outgoing HTTP only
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
`outfits` and `outfit_items` hold saved outfits (a named set of items; deleting an item removes it from outfits).
`jobs` is the work queue: kind (`cutout` today), item, status (`pending`, `running`, `done`, `failed`), error.
Uploads are re-encoded: orientation fixed, longest side at most 2000 px, JPEG, plus a 480 px WebP thumbnail.

## Worker protocol
The worker (`tools/worker`) polls `POST /api/worker/claim?kinds=cutout`. The server marks the job running and returns
the job with a photo URL; the worker downloads it, does the work, and sends the result to
`/api/worker/jobs/{id}/complete` (or `/fail`). A job claimed more than 10 minutes ago is handed out again, so
closing the worker or shutting the desktop down never loses work. `/api/status` reports queue size and whether a
worker has polled in the last 30 seconds; the web UI shows it. Try-on renders will be another job kind.
There is no worker authentication, same as the rest of the app.

## Roadmap
1. **Done:** profiles, wardrobe database, photo upload (camera, file picker, drag and drop), web UI.
2. **Done:** job queue and desktop worker, background removal for new items (`cutout`).
3. **Done:** outfit builder: pick items, see a flat lay immediately, save outfits, "Surprise me" picks a random combination.
   The flat lay is drawn in the browser from the cutouts (items without one yet keep their photo background).
4. Try-on renders queued to the worker (FASHN VTON 1.5, see `tools/tryon-test`), cached per outfit.
5. Layered outfits (jacket over shirt), shoes and accessories alongside the render, tag suggestions via Ollama.
