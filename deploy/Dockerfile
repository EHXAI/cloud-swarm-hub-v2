FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends git openssh-client \
    && rm -rf /var/lib/apt/lists/*

RUN useradd --create-home --shell /bin/sh swarm
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY hub ./hub
COPY dashboard ./dashboard
COPY skills ./skills
COPY scripts ./scripts

RUN mkdir -p /data /worktrees && chown -R swarm:swarm /app /data /worktrees
USER swarm

ENV SWARM_HOST=0.0.0.0 \
    SWARM_PORT=8000 \
    SWARM_DB_PATH=/data/swarm.db \
    SWARM_WORKTREE_DIR=/worktrees

EXPOSE 8000
CMD ["uvicorn", "hub.main:app", "--host", "0.0.0.0", "--port", "8000"]
