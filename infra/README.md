# Infra

- `docker-compose.yml` — Phase 1 local/single-VM stack (§1.4)
- `backend.env` — dev-only env values for the backend containers (dummy
  secrets, never committed with real values — §9.5)
- `helm/` — Final Phase Kubernetes charts (not yet built)
- CI: see `.github/workflows/ci.yml` at repo root
