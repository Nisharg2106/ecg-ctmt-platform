# Infra

- `docker-compose.yml` — Phase 1 local/single-VM dev stack (§1.4)
- `docker-compose.prod-test.yml` — Production-image HTTPS verification stack (`ecg-backend:ci`, `ecg-frontend:ci`, `tls-proxy`)
- `backend.env` — dev-only env values for the backend containers (never committed — §9.5)
- `helm/` — Final Phase Kubernetes charts (not yet built)
- CI: see `.github/workflows/ci.yml` at repo root

## Running `docker-compose.prod-test.yml` (HTTPS)

1. Generate ephemeral throwaway secrets and a local self-signed TLS certificate (never commit `infra/tls/*.pem`):
   ```bash
   openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj "/CN=localhost" \
     -addext "subjectAltName=DNS:localhost,IP:127.0.0.1" \
     -keyout infra/tls/key.pem -out infra/tls/cert.pem
   ```
2. Export ephemeral `PT_DB_PASSWORD`, `PT_JWT_SECRET`, `PT_S3_ACCESS`, `PT_S3_SECRET`, `PT_HMAC_KEY` (and optionally `PT_HTTPS_PORT`, `PT_API_BASE_URL`, `PT_API_ORIGIN`, `PT_CORS_ORIGIN`, `PT_BACKEND_PORT` if remapping ports).
3. Start the stack:
   ```bash
   docker compose -f infra/docker-compose.prod-test.yml up -d --build
   ```
