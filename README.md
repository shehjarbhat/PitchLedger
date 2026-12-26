# PitchLedger

Run a small football league from one laptop. Record scores, see standings and export a PDF snapshot. Built with Python, SQLite, ReportLab and browser JavaScript.

## Start on macOS or Linux

Use Python 3.12. Open a terminal in the extracted folder.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest -v
python server.py
```

Open http://127.0.0.1:8765 and paste the temporary key from your terminal into the dashboard. Keep it private. Lock clears the browser view. Restart the server to rotate the key. Scores remain in league.sqlite. To correct a result, remove the incorrect entry and enter the corrected score.

## Try a miniature season

Record Green 2–0 Red, Red 1–1 Blue and Blue 3–1 Green. Blue should finish on four points, Green on three and Red on one. Download the table, remove the first match and compare the new standings with the snapshot.

## API

Supply Authorization: Bearer followed by the temporary key on all API calls.

- GET /league returns results and the ordered table.
- POST /matches accepts JSON such as `{"home":"Green","away":"Red","homeGoals":2,"awayGoals":0}` and returns the new ID.
- DELETE /matches/{id} removes a result.
- POST /exports queues a snapshot and returns a job ID with HTTP 202.
- GET /exports/{id} returns 202 while pending, 200 with PDF bytes on success, 500 for a failed job or 404 for an unknown or expired ID.

## Scope and checks

Single operator, single local process, one league. Keep the server on loopback. The web server is intended for local demos. Do not expose it directly to the internet. Use fictional data for demonstrations. Club names accept up to 28 ASCII characters with limited punctuation. Equal teams are ranked by goal difference, goals scored and finally name. Each submission records a new match, including repeat fixtures.

SQLite stores matches and report snapshots. A bounded in-process queue handles exports. Interrupted jobs are marked failed on the next launch. Successful exports trigger cleanup of older completed jobs outside the latest 25 entries.

The integration test uses a temporary database and a real local HTTP server. It covers authorization, validation, ranking, database reads, report delivery, snapshot consistency and deletion. Browser interaction requires a separate manual check. AI assistance was used for implementation, tests and documentation.
