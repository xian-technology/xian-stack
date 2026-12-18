FROM node:24-alpine

WORKDIR /usr/src/app

COPY docker/postgraphile/package.json ./package.json
COPY docker/postgraphile/package-lock.json ./package-lock.json
RUN npm ci --omit=dev
COPY docker/postgraphile/public-proxy.mjs ./public-proxy.mjs
COPY docker/postgraphile/readiness.mjs ./readiness.mjs
COPY docker/postgraphile/graphile.config.mjs ./graphile.config.mjs
COPY docker/postgraphile/query-limits.mjs ./query-limits.mjs
COPY docker/postgraphile/connection-string.mjs ./connection-string.mjs
COPY docker/postgraphile/start-postgraphile.sh ./start-postgraphile.sh
COPY docker/postgraphile/wait-for-bds-schema.mjs ./wait-for-bds-schema.mjs

RUN chmod +x ./start-postgraphile.sh

ENV POSTGRAPHILE_REQUIRE_READY=1
ENV PATH="/usr/src/app/node_modules/.bin:${PATH}"

# The GraphQL server is the stack's most exposed service; it needs no root.
USER node

EXPOSE 5000

CMD ["/usr/src/app/start-postgraphile.sh"]
