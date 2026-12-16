# Deploying the website (Render API + Vercel frontend)

## 0. Build the website data (once per new simulation results)
```
source .venv/bin/activate
python3 scripts/build_web_results.py
git add -f results/replays results/web_results.json frontend
```
`-f` is needed if `results/replays` is ignored by .gitignore. Replays are small (about 0.4 MB each).

## 1. Test locally before deploying
```
pip install -r backend/requirements-api.txt httpx pytest
PYTHONPATH=. pytest -q backend/tests/test_api.py
uvicorn backend.api.main:app --port 8000          # http://localhost:8000/health
cd frontend && python3 -m http.server 5500         # http://localhost:5500
```

## 2. Render (API)
1. render.com → New → Blueprint → pick this repository (it reads `render.yaml`).
2. Wait for the build. Open `https://<service>.onrender.com/health` and check `"status":"ok"`.
3. The free plan sleeps when idle; the first request can take up to a minute. The website falls back to its own static copy of the data if the API does not answer in 8 s.

## 3. Vercel (frontend)
1. vercel.com → Add New → Project → pick this repository.
2. Root Directory: `frontend`. Framework Preset: Other. No build command, no output directory.
3. Deploy. Open the URL.

## 4. Connect them
1. Edit `frontend/config.js`: set `API_URL` to your Render URL (no trailing slash).
2. `git add frontend/config.js && git commit -m "Point frontend at API" && git push` (Vercel redeploys).
3. Optional: set `ALLOWED_ORIGINS` on Render to your Vercel URL instead of `*`.
4. The badge under the title should read "Data source: live API (Render)".
