# The web server: secure addresses, the showroom app, the admin app and the website.
FROM node:22-alpine AS build
# Not /src: the admin app maps "/src/" addresses to its source folder.
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
ENV NODE_OPTIONS=--max-old-space-size=1024
RUN npm run build && npm run build:admin
# The website still has yellow blanks to fill in: show a holding page instead of publishing them.
COPY website/ /website/
COPY deploy/coming-soon.html /coming-soon.html
RUN if grep -ql '<mark>' /website/*.html; then rm -rf /website && mkdir /website && mv /coming-soon.html /website/index.html; fi

FROM caddy:2-alpine
COPY deploy/Caddyfile /etc/caddy/Caddyfile
COPY --from=build /build/dist /srv/app
COPY --from=build /build/dist-admin /srv/admin
COPY --from=build /website /srv/website
