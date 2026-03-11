FROM us-docker.pkg.dev/gemini-code-dev/gemini-cli/sandbox:0.32.1

USER root

RUN apt-get update && apt-get install -y --no-install-recommends \
    python3-pip python-venv \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip3 install --no-cache-dir -r requirements.txt --break-system-packages

