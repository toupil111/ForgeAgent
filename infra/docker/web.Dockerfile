FROM node:20-alpine AS build

WORKDIR /app
# 构建阶段用 Node 生成静态页面；最终镜像只保留 Nginx 和构建产物。
COPY frontend/package.json frontend/package-lock.json frontend/tsconfig.json frontend/vite.config.ts frontend/index.html ./
COPY frontend/src ./src
COPY frontend/public ./public
COPY frontend/eslint.config.js ./
# package-lock 历史上包含多个 registry 主机；容器构建统一回官方 registry，
# 避免其中一个镜像超时后 npm 10 提前退出并留下不完整的 node_modules。
RUN npm ci --include=dev --no-audit --no-fund \
    --registry=https://registry.npmjs.org --replace-registry-host=always \
    && npm run build

FROM nginx:alpine
COPY --from=build /app/dist /usr/share/nginx/html
COPY infra/docker/nginx.conf /etc/nginx/conf.d/default.conf
EXPOSE 80
