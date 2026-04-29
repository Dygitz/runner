# Runner

Local-first 5K coaching app that I built in an afternoon because I don't want to pay for Runna. The UI is React + TypeScript. The local backend is Python + SQLite.

## Run Locally

Open two PowerShell terminals.

Terminal 1:

```powershell
npm.cmd run backend
```

Terminal 2:

```powershell
npm.cmd run dev
```

Then open http://127.0.0.1:1420.

## Architecture

```text
React UI
  -> fetches http://127.0.0.1:8765/api/backend
Python HTTP server
  -> calls python/app_api.py commands
SQLite
  -> data/app.sqlite
```

The Python server owns local file parsing, SQLite writes, fitness estimates, pace zones, and workout selection. The browser UI owns screens, forms, and file upload.

## Apple Health Import

Use the Upload screen and choose an Apple Health `export.zip` or `export.xml`. The browser uploads the file to the local Python server, which parses running workouts and stores the result in SQLite.

You can also paste a local path to an export file if the Python server can read that path.

## Useful Commands

```powershell
npm.cmd run backend       # Python local API server on 127.0.0.1:8765
npm.cmd run dev           # React dev server on 127.0.0.1:1420
npm.cmd run typecheck     # TypeScript check
npm.cmd run build         # production frontend build
python python/app_api.py get_state
```
