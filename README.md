# Preventive Health Checkup (PHC)

## GitHub Pages frontend

The static frontend is in `docs/` and is the only part that GitHub Pages can host.

1. Push this repository to GitHub.
2. Open **Settings → Pages**.
3. Select **Deploy from a branch**, choose your default branch, and set the folder to **/docs**.
4. Save and wait for the deployment.
5. Open `docs/config.js` and set `apiBaseUrl` to your separately deployed HTTPS FastAPI backend URL, then commit the change.

Example:

```js
window.PHC_CONFIG = {
  apiBaseUrl: "https://your-api.example.com"
};
```

Keep the value empty only if you are intentionally publishing a static preview. The questionnaire needs the backend to create sessions, save answers, and return package results. The staff console also needs the backend and its admin authentication.

## Backend (not hosted by GitHub Pages)

`phc_app/` contains the FastAPI application, PostgreSQL schema, questionnaire/rules, and Laya client. Deploy it separately on a Python-capable host with PostgreSQL and the required environment variables. Configure CORS on the API to allow your exact GitHub Pages origin. Use HTTPS. Never put database credentials, admin tokens, or model secrets in `docs/config.js` or any frontend file.

See `phc_app/requirements.txt`, `.env.example`, and `phc_app/schema.sql` for backend setup. Do not commit `.env`, credentials, database dumps, or model weights.

## Repository layout

- `docs/` — GitHub Pages static frontend (patient form, staff console, styles, Telugu translations, config)
- `phc_app/app/` — FastAPI application and questionnaire/rule data
- `phc_app/schema.sql` — PostgreSQL schema
- `phc_app/requirements.txt` — Python dependencies

## Important limitation

GitHub Pages cannot execute FastAPI/Python, connect directly to PostgreSQL, or run the Laya model. A working deployment therefore requires a separately hosted backend. This repository is prepared for that split; it does not provision the backend host.
