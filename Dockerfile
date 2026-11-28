# Ticket Radar as a container image.
# Production runs on S3 + CloudFront; this image is built in CI on every PR and published
# to GitHub Container Registry on each release, so the app can move to ECS, EKS or
# Argo CD later without changing the pipeline.

FROM node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
ARG GITHUB_SHA=local
ENV GITHUB_SHA=$GITHUB_SHA
RUN npm run build

FROM nginx:1.27-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s CMD wget -qO- http://127.0.0.1:8080/health.json | grep -q '"status": "ok"' || exit 1
