<p align="center">
  <img src="frontend/public/logo.png" alt="Aero Bound Ventures logo" width="120" />
</p>

<h1 align="center">Aero Bound Ventures</h1>

<p align="center">
  The flight booking app built in the YouTube series, with Next.js and FastAPI.
</p>

> [!WARNING]
> **For learning only. Do not use it with real customers or payments.**
> Known problems include ticket files that are not private, repeated requests
> that can book twice, and emails that can be lost. Use test credentials only.

## Features

- Search, price, book and cancel flights with Amadeus
- Pay and request refunds with Pesapal
- Sign in with a password or Google
- Get email and live notifications
- Manage bookings, tickets and permissions as an admin

## How it works

```text
Next.js ── REST and SSE ── FastAPI ─┬─ PostgreSQL
                                    ├─ Redis (cache, live updates)
                                    ├─ Kafka ── worker (emails, notifications)
                                    └─ Amadeus, Pesapal, Cloudinary, Google
```

| Folder | Contents |
|---|---|
| `backend/` | API, worker, migrations, tests and Docker Compose |
| `frontend/` | Next.js app |
| `helm/`, `gitops/`, `terraform/` | Kubernetes and AWS deployment |

## Run it locally

You need Docker, Node.js 20.9 or later, and your own
[Doppler](https://docs.doppler.com/docs/install-cli) project containing the
settings in [`backend/.env.example`](backend/.env.example). Amadeus test
credentials are required, or the API will not start.

**Backend**

```bash
cd backend
doppler login
doppler setup
export DOPPLER_TOKEN="$(doppler configs tokens create docker --max-age 15m --plain)"
docker compose up -d --wait db redis kafka
docker compose build fastapi-app
docker compose run --rm migrate
docker compose up -d fastapi-app notification-worker
```

API docs: `http://localhost:8000/docs`

**Frontend**

```bash
cd frontend
npm install
echo "NEXT_PUBLIC_API_BASE_URL=http://localhost:8000/api/v1" > .env.local
npm run dev
```

App: `http://localhost:3000`

**Updating an older copy?** Rebuild the backend image, then run
`docker compose run --rm migrate`.

See the [backend guide](backend/README.md) for configuration, migrations and
deployment.

## Run the tests

The backend tests need [uv](https://docs.astral.sh/uv/) and PostgreSQL on port 5432.

```bash
docker run -d --rm --name test-db -p 5432:5432 -e POSTGRES_PASSWORD=postgres postgres:16
cd backend && PYTHONPATH=..:. doppler run -- uv run pytest
cd ../frontend && npx tsc --noEmit
```

## License

MIT
