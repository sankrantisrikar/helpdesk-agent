# Not built or run by the author: the build environment had no Docker daemon.
FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
# Keep the database on a mounted volume so it survives the container.
ENV HELPDESK_DB=/data/helpdesk.db
VOLUME /data
# Default: run the tests. Override the command to seed, run the agent or approve.
#   docker run --rm -v helpdesk-data:/data ticket-agent python -m helpdesk.seed
#   docker run --rm -v helpdesk-data:/data ticket-agent python -m agent.run --all
#   docker run --rm -it -v helpdesk-data:/data ticket-agent python -m helpdesk.approve list
CMD ["python", "-m", "pytest", "-q"]
