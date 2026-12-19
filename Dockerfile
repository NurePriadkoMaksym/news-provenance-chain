# One image for every service (node, deployer, oracle, API, web): Node for Hardhat + the UI, Python for ML / oracle / API.
FROM node:20-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends python3 python3-pip python3-venv curl && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt ./
RUN python3 -m venv /opt/venv && /opt/venv/bin/pip install --no-cache-dir -r requirements.txt
ENV PATH="/opt/venv/bin:$PATH"
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/package.json frontend/package-lock.json* frontend/
RUN cd frontend && npm install --no-audit --no-fund
COPY . .
RUN cd frontend && npx vite build
