FROM node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
# Exact versions of the lockfile (npm ci); cache mount kept across rebuilds; long fetch
# timeout and retries for slow networks.
RUN --mount=type=cache,target=/root/.npm,sharing=locked \
    npm ci --fetch-timeout=600000 --fetch-retries=6 --no-fund
COPY . .
# Empty: the page calls the API on its own origin, through the proxy below.
ARG VITE_API_URL=""
ARG VITE_WS_URL=""
ENV VITE_API_URL=$VITE_API_URL
ENV VITE_WS_URL=$VITE_WS_URL
RUN npm run build

# Unprivileged nginx (uid 101, port 8080): the reverse proxy and static server.
FROM nginxinc/nginx-unprivileged:1.29-alpine
COPY --from=build /app/dist /usr/share/nginx/html
COPY nginx/default.conf.template /etc/nginx/templates/default.conf.template
# Only the variables of the template are substituted (nginx's own $vars stay intact).
ENV NGINX_ENVSUBST_FILTER="^(WEB_AUTH_REALM|API_INTERNAL_TOKEN)$"
EXPOSE 8080
