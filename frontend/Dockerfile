# ==============================================================================
# ECG-CTMT Platform — Frontend Multi-Stage Dockerfile
# Satisfies: GAP-03 (Hardened production build served via Nginx)
# Target 'production' is default; 'dev' is available for local hot-reload
# ==============================================================================

# --- Stage 1: Dependency Installation ---
FROM node:20-slim AS deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci

# --- Stage 2: Local Development (Hot Reloading) ---
FROM deps AS dev
WORKDIR /app
COPY . .
EXPOSE 5173
CMD ["npm", "run", "dev"]

# --- Stage 3: Production Static Asset Compilation ---
FROM deps AS builder
WORKDIR /app
COPY . .
ARG VITE_API_BASE_URL=/api/v1
ENV VITE_API_BASE_URL=${VITE_API_BASE_URL}
RUN npm run build

# --- Stage 4: Production Runtime (Nginx Alpine) ---
FROM nginx:1.27-alpine AS production

# Copy compiled static assets from builder
COPY --from=builder /app/dist /usr/share/nginx/html

# Copy custom Nginx configuration (SPA routing, security headers, compression)
COPY nginx.conf /etc/nginx/conf.d/default.conf

# Security: Ensure cache permissions
RUN chown -R nginx:nginx /usr/share/nginx/html && \
    chmod -R 755 /usr/share/nginx/html && \
    chown -R nginx:nginx /var/cache/nginx && \
    chown -R nginx:nginx /var/log/nginx && \
    touch /var/run/nginx.pid && \
    chown -R nginx:nginx /var/run/nginx.pid

EXPOSE 80

HEALTHCHECK --interval=30s --timeout=5s --retries=3 --start-period=5s \
    CMD wget -qO- http://localhost/healthz || exit 1

CMD ["nginx", "-g", "daemon off;"]
