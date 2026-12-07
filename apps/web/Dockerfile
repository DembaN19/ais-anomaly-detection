FROM node:22-alpine AS build
WORKDIR /app
COPY package.json .
# npm cache mount kept across rebuilds; long fetch timeout and retries for slow networks.
RUN --mount=type=cache,target=/root/.npm,sharing=locked \
    npm install --fetch-timeout=600000 --fetch-retries=6 --no-audit --no-fund
COPY . .
ARG VITE_API_URL=http://localhost:8000
ARG VITE_WS_URL=ws://localhost:8000/ws/ais
ENV VITE_API_URL=$VITE_API_URL
ENV VITE_WS_URL=$VITE_WS_URL
RUN npm run build

FROM nginx:1.29-alpine
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 80
CMD ["nginx", "-g", "daemon off;"]
