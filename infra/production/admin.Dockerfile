ARG NODE_IMAGE
ARG NGINX_IMAGE
FROM ${NODE_IMAGE} AS build
WORKDIR /build
COPY admin/package.json admin/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY admin/ ./
RUN npm run build
FROM ${NGINX_IMAGE}
COPY --from=build /build/dist /usr/share/nginx/html
COPY infra/production/nginx.conf.template /etc/nginx/hyzmat.conf.template
COPY infra/production/nginx-entrypoint.sh /usr/local/bin/hyzmat-nginx
USER 101:101
ENTRYPOINT ["/bin/sh", "/usr/local/bin/hyzmat-nginx"]
