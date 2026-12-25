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
`profiles` → `items` (name, category, color, season, notes, shot, focus, photo, thumb, cutout) and `person_photos`.
`outfits` and `outfit_items` hold saved outfits (a named set of items; deleting an item removes it from outfits).
`renders` holds try-on results: an outfit, a person photo, the garments used (`steps`), status and the result image.
`jobs` is the work queue: kind (`cutout` today), item, status (`pending`, `running`, `done`, `failed`), error.
Uploads are re-encoded: orientation fixed, longest side at most 2000 px, JPEG, plus a 480 px WebP thumbnail.

## Worker protocol
Automatic photos go to `POST /api/profiles/{pid}/imports`. The `imports` table holds temporary original and thumbnail names, job status, claim time and a JSON list of garment proposals. The worker submits a multipart manifest with one PNG per detected piece. The server validates the batch and rechecks the claim before publishing previews. Review, retry and discard are profile-scoped. Approval creates all checked items in a single transaction using independent copies and deletes the draft. Closing the dialog leaves drafts available after a reload.

The desktop worker polls `POST /api/worker/claim?selection=1&kinds=analyze,cutout`
and adds `,render` when try-on is loaded. A worker without `selection=1` receives only unselected flat lays.
For manual cutouts, the response supplies the source URL, category, shot type and optional focus rectangle
`[left, top, right, bottom]` in fractions of the oriented image. The worker sends a transparent PNG
to the exact `complete_url` or reports a processing error to `fail_url`. Cutout URLs carry the claim timestamp.
After 10 minutes the server can reassign an abandoned job and reject the previous worker's response.
Updating photo type, category or focus replaces the job. A same-input retry keeps the last usable image.
The server rechecks ownership of the job after PNG processing, before changing the file reference.
The worker sends a heartbeat every 10 seconds during a job and reports successful timings. A capability is offline after 30 seconds without a claim or heartbeat. ETA sums expected durations for queued work and remaining time for active work. Initial estimates are 12 seconds for analysis, 5 for cutouts and 40 for renders. Subsequent timings use a moving average, reset on server restart. ETA is unavailable if a needed capability is offline.

For try-on, an unselected worn photo uses the original in model mode. A selected item must have a successful
cutout and uses flat-lay mode so the whole scene is never sent as the selected garment.
Changing a render input marks affected cached renders stale.

Try-on renders are a second job kind (`render`) stored in the `renders` table, which doubles as their queue.
The server decides what to render: a dress, or a top (a jacket if there is no top) followed by bottoms. Shoes and
accessories are never sent to the model (it only has tops, bottoms and one-pieces); the UI shows them beside the render.
A render can be requested with `masked`, which turns off FASHN's `segmentation_free` mode for stubborn original clothes. The claim response carries the person photo, the
garments in order, and the URLs to report back to, so the worker needs no knowledge of the data model. The worker
dresses the person one garment at a time, feeding each result into the next step. A render remembers which items and
photo it was made from; when the outfit changes the render is marked outdated and the UI falls back to the flat lay.
Asking again for an unchanged outfit returns the saved render instead of queuing a new one.
There is no worker authentication, same as the rest of the app.

## Roadmap
1. **Done:** profiles, wardrobe database, photo upload (camera, file picker, drag and drop), web UI.
2. **Done:** job queue and desktop worker, background removal for new items (`cutout`).
3. **Done:** outfit builder: pick items, see a flat lay immediately, save outfits, "Surprise me" picks a random combination.
   The flat lay is drawn in the browser from the cutouts (items without one yet keep their photo background).
4. **Done:** try-on renders queued to the worker (FASHN VTON 1.5, see `tools/tryon-test`), saved per outfit and photo.
5. Ideas: layered outfits (jacket over shirt), shoes and accessories alongside the render, tag suggestions via Ollama, render all outfits at once.
