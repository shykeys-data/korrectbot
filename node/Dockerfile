# KorrectBot — Node.js build (no npm dependencies except the optional jpeg-js)
FROM node:22-alpine

ENV NODE_ENV=production \
    DATA_DIR=/app/data \
    CONFIG_PATH=/app/config.js \
    PORT=3000

WORKDIR /app

COPY package.json ./
RUN npm install --omit=dev --no-audit --no-fund && npm cache clean --force

COPY src ./src
COPY config.js ./

# run as the image's unprivileged "node" user; /app/data holds the database and feed cache
RUN mkdir -p /app/data && chown node:node /app/data
USER node
VOLUME ["/app/data"]
EXPOSE 3000

HEALTHCHECK --interval=60s --timeout=5s --start-period=30s --retries=3 \
  CMD wget -qO- http://127.0.0.1:3000/health >/dev/null || exit 1

CMD ["node", "src/server.js"]
