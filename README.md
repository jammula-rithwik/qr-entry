# QR Entry

Private, single-use QR codes plus a scanner that admits each code exactly once.

- **Generator** — creates any number of codes (200 by default). Every token is
  128 bits of OS randomness: no sequence, no prefix, no link to the next code.
- **Scanner** — a phone or laptop page that reads a code and answers
  **ACCESS GRANTED**, **ALREADY SCANNED**, or **INVALID CODE**.
- **One entry per code** — a single atomic database update decides the winner,
  so two people scanning the same code at the same second cannot both get in.
- **Online database** — point it at Postgres and several phones can scan
  different events at the same time against one shared database.

```
qr-entry/
  app.py             scanner server (Flask)
  generate.py        makes the codes and the QR images
  db.py              database + the atomic "claim" statement
  templates/         scanner page
  static/            styles and camera logic
  tests/             end-to-end checks
  output/qr/         generated PNGs (random file names)
  output/*.csv       token list — keep private
  tickets.db         local SQLite database (created on first run)
```

## 1. Install

```powershell
cd C:\Users\Rithwik\Desktop\HR\qr-entry
pip install -r requirements.txt
```

## 2. Make the codes

```powershell
python generate.py --count 200
```

Options:

| flag | meaning |
| --- | --- |
| `--count 200` | how many codes to create |
| `--event default` | event key; a code only works for its own event |
| `--sheet` | also write a printable HTML page of all codes |
| `--out output` | where images and the CSV go |

You get:

- `output/qr/*.png` — the QR images, named with random hex, so the folder
  shows no order and no hint about any token.
- `output/tokens-<event>-<batch>.csv` — the only file linking a code to its
  image. **Keep it private.**
- `output/qr-<event>-<batch>.zip` — the images zipped.

Re-running adds a new batch; it never reuses a token.

## 3. Run the scanner

```powershell
python app.py
```

Open <http://localhost:5000>. On the same network, other devices can use the
address printed at startup (e.g. `http://10.0.0.5:5000`).

> Phones only allow camera access over **HTTPS** (or `localhost`). On plain
> `http://192.168.x.x` the camera stays blocked and the page falls back to
> "Enter code". For a phone at the door, deploy it (step 6) or use a laptop.

## 4. At the door

- Green **ACCESS GRANTED** — valid, first scan; the code is now used.
- Red **ALREADY SCANNED** — shows the time it was first used.
- Red **INVALID CODE** — unknown code, or a code from another event.

The counter (`used / total`) refreshes on every scan and every 15 seconds, so
several phones stay in sync. **Recent** lists the latest check-ins. **Enter
code** handles a code that will not scan and is handy for testing.

**Admin** holds the two setup actions:

- **Generate & download** — creates a fresh batch in the live database and
  downloads a zip with the images plus the private token list. This is how you
  make codes on a deployed server without touching a terminal.
- **Reset all scans** — puts every used ticket in the current event back to
  unused. It asks for confirmation and is meant for before the doors open.

### A second event

```powershell
python generate.py --count 150 --event gala
```

Then scan at `http://host/?event=gala`. Codes from `default` are rejected
there and the two events never share a counter.

## 5. Staff PIN

Set `STAFF_PIN` to make every API call require the PIN; the page then shows a
small unlock dialog once per device.

```powershell
$env:STAFF_PIN = "4821"
python app.py
```

## 6. Deploy a permanent URL

One click, no local setup afterwards. The blueprint creates the web service
**and** its Postgres database, then asks you for a staff PIN.

1. Open the deploy link for this repo on Render:
   `https://render.com/deploy?repo=https://github.com/jammula-rithwik/qr-entry`
2. Sign in with GitHub when asked (free account, no card).
3. Pick a name, type a `STAFF_PIN`, click **Apply**.
4. Wait for the build. Open `https://<your-name>.onrender.com/healthz` until
   it returns `{"ok":true, "total":0}`.
5. Open `https://<your-name>.onrender.com/?event=default`, enter the PIN,
   press **Admin → Generate & download**, and you get the QR zip straight from
   the live database. Print it, hand the codes out, done.

That URL is permanent and already HTTPS, so phone cameras work for anyone.

Free-tier notes:

- The web service sleeps after ~15 minutes idle and takes up to a minute to
  wake. Open the link a few minutes before doors open, or ping `/healthz`.
- Render's free Postgres expires after the trial window. For a database that
  stays forever, create one at neon.tech and set `DATABASE_URL` yourself
  (delete the `databases:` block in `render.yaml` first), then generate codes
  from the deployed app's **Admin** page.

### Other hosts

The `Dockerfile` works on Railway, Fly, Koyeb or any Docker host. The only
requirements are: HTTPS, a `DATABASE_URL` that persists, and `STAFF_PIN`.

## 7. How the security works

- Tokens are `secrets.token_urlsafe(16)` — 128 bits. Guessing one is not
  practical, and knowing one tells you nothing about the others.
- The database is the only authority. A code that is not in it is invalid, so
  copies of a screenshot are useless once the original is used.
- `UPDATE ... WHERE token = ? AND status = 'unused'` is atomic: concurrent
  scans of one code yield exactly one `GRANTED`.
- Event isolation means a code issued for one event cannot enter another.
- The scanner API is guarded by `STAFF_PIN` when set. Treat the PIN like the
  door key and change it between events.

## 8. Tests

```powershell
python -m unittest discover -s tests -v
```

Covers: first scan grants, second denies, forged codes rejected, event
isolation, eight simultaneous scans of one code admitting exactly one person,
stats, reset, PIN enforcement, and that generated codes share no pattern.

## 9. Troubleshooting

| symptom | fix |
| --- | --- |
| "Camera unavailable" on a phone | open the HTTPS URL, allow camera access, tap Retry |
| Camera never starts on a laptop | another app is using it; close it and tap Retry |
| "No connection" on scan | the server or database is unreachable; check the network |
| Every scan says Invalid | codes were generated against a different database or event |
| Counter stuck at 0 / 200 | the event key in the URL does not match the codes |
