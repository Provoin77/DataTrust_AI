FROM node:20-bullseye

WORKDIR /app
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY package.json ./
RUN npm install --no-audit --no-fund \
    && test -x ./node_modules/.bin/hardhat \
    && ./node_modules/.bin/hardhat --version

COPY . .
RUN chmod +x scripts/start-node-and-deploy.sh
EXPOSE 8545
CMD ["./scripts/start-node-and-deploy.sh"]
