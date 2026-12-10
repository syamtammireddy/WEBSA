# Deployment

## Docker Compose

Run `docker compose up -d --build --wait` from the project root. The dashboard is available at `http://localhost:5173` and the API health check at `http://localhost:5173/api/health`.

Compose serves the built dashboard and proxies API calls, WebSockets, and screenshots on the same origin. It keeps SQLite data and reports in `backend/data` and `backend/storage`. Copy `.env.example` to `.env` if you want to configure a cloud planner.

## GitHub and Render

1. Connect the GitHub repository in Render and choose **New > Blueprint**.
2. Select the `main` branch and the root `render.yaml`.
3. After the service is live, open the URL shown in Render. Check `/api/health` on that same URL.

The Blueprint builds one Docker web service with the dashboard, API, WebSockets, and browser runtime. Amazon search uses the built-in planner. Set `GEMINI_API_KEY` or `OPENAI_API_KEY` in the Render service environment to enable cloud planning.

The free service can sleep after inactivity. Its local SQLite database and reports use ephemeral storage. Keep credentials and local `.env` files outside Git.
