FROM node:20-bookworm AS build

ARG NPM_REGISTRY=https://registry.npmmirror.com
ARG VITE_API_PREFIX=/api

WORKDIR /app
RUN corepack enable && corepack prepare pnpm@10 --activate

COPY package.json ./
RUN pnpm install --registry=$NPM_REGISTRY

COPY . .
ENV VITE_API_PREFIX=$VITE_API_PREFIX
RUN pnpm build

FROM nginx:alpine
COPY --from=build /app/dist /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf
EXPOSE 80
CMD ["nginx", "-g", "daemon off;"]
