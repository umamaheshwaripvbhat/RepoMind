FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# System utilities needed for container healthchecks, Git cloning, and Gitleaks secret scanning
ARG GITLEAKS_VERSION=8.24.2
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    git \
    && ARCH="$(dpkg --print-architecture)" \
    && case "$ARCH" in \
        amd64) GL_ARCH="x64" ;; \
        arm64) GL_ARCH="arm64" ;; \
        *) echo "Unsupported arch: $ARCH" && exit 1 ;; \
       esac \
    && curl -fsSL "https://github.com/gitleaks/gitleaks/releases/download/v${GITLEAKS_VERSION}/gitleaks_${GITLEAKS_VERSION}_linux_${GL_ARCH}.tar.gz" \
       | tar -xz -C /usr/local/bin gitleaks \
    && chmod +x /usr/local/bin/gitleaks \
    && rm -rf /var/lib/apt/lists/*

# Install Python dependencies first to leverage Docker layer caching
# Note: ML/embedding weights are intentionally NOT downloaded in Stage 0.
COPY pyproject.toml ./
RUN pip install --upgrade pip && pip install --no-cache-dir -e ".[dev]"

COPY . .

RUN mkdir -p /data/repos /root/.cache/huggingface

EXPOSE 8000
