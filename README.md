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

**Your 200 codes are already loaded.** `seed/default.json` holds their
SHA-256 hashes, and the app loads them into an empty database on first boot.
The printed QR codes work immediately on a fresh deployment, and the seed
file cannot be turned back into scannable codes.

```
qr-entry/
  app.py             scanner server (Flask)
  generate.py        makes new codes and QR images
  import_codes.py    loads already-printed codes into a database
  db.py              database, hashing, and the atomic "claim" statement
  seed/default.json  hashes of the 200 issued codes (safe to publish)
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

## 2. Codes

The 200 codes in `output/` are the ones handed out. They are already in
`seed/default.json`, so every deployment starts with them. Nothing else is
needed.

### Importing codes you already printed

```powershell
python import_codes.py --csv output/tokens-default-batch-....csv
```

This hashes each token, inserts it into the configured database, and rewrites
`seed/default.json` so future deployments start with the same set.

### Creating an additional batch (optional)

```powershell
python generate.py --count 50 --event default
```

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

### One link for any device, right now

```powershell
.\start-link.ps1
```

Starts the scanner and a public HTTPS tunnel, then prints an address like
`https://something-words.trycloudflare.com`. Open that on any phone, tablet or
laptop — anywhere, any network. Camera works because it is HTTPS.

The catch: the link only lives while your PC is on and that window is open,
and it changes each time you restart it. For a link that never changes, deploy
it (section 6).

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

**Admin** holds the setup action:

- **Reset all scans** — puts every used ticket in the current event back to
  unused. It asks for confirmation and is meant for before the doors open.

On the Python build there is also **Generate & download**, which creates an
extra batch in the live database. The Cloudflare build leaves it out: your
codes already exist, and new ones are made with `generate.py`.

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

## 6. A permanent link

### Cloudflare Workers (free, no card, PC can be off)

The same scanner also runs on Cloudflare's free plan, with a D1 database
instead of SQLite. No card, no sleeping container, and a permanent
`https://<name>.<you>.workers.dev` address.

```powershell
cd cloudflare
npm install
.\deploy.ps1
```

The script opens one browser page for you to sign in (email is enough), then
creates the database, loads your 200 codes and prints the link.

- 100,000 requests a day, far more than a door needs.
- Codes are stored as hashes, exactly like the Python version.
- Change the PIN later with `npx wrangler secret put STAFF_PIN`.
- Re-run `.\deploy.ps1` after changing code; state survives.

### Render (Blueprint deploys now ask for a card)

`render.yaml` and the `Dockerfile` still work if you ever add payment details,
but the Blueprint flow requires a card on file, so it is not the free path.

### Other hosts

The `Dockerfile` works on Railway, Fly, Koyeb or any Docker host. The only
requirements are: HTTPS, a `DATABASE_URL` that persists, and `STAFF_PIN`.

## 7. How the security works

- Tokens are `secrets.token_urlsafe(16)` — 128 bits. Guessing one is not
  practical, and knowing one tells you nothing about the others.
- The database stores only SHA-256 hashes of tokens, never the token itself.
  A dumped database, a backup, or the seed file cannot be turned back into
  working codes, while a scanned code still matches exactly.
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
