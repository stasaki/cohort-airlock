# airlock-stats image. Build from the repository root (airlock_core/ is shared with other airlocks):
#   podman build -t localhost/airlock-stats -f airlock-stats/Dockerfile .
FROM docker.io/library/python:3.12-slim

WORKDIR /app
# git: inventory.py checks the history of repositories it finds; tzdata: local times in list_files/file_info
RUN apt-get update && apt-get install -y --no-install-recommends git tzdata && rm -rf /var/lib/apt/lists/*
COPY airlock-stats/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY airlock_core/ ./airlock_core/
COPY config/profiles/ ./profiles/
COPY airlock-stats/server.py airlock-stats/common.py airlock-stats/fileinfo.py airlock-stats/shapes.py \
     airlock-stats/runner_output.py airlock-stats/inventory.py airlock-stats/classify.py airlock-stats/export.py ./
COPY airlock-stats/formats/ ./formats/

# Site settings (TZ, ID_COLUMNS, MIN_CELL, PRIVACY_PROFILE, ...) are passed at run time; see docs/configuration.md.
ENV DATA_ROOT=/data \
    TZ=UTC \
    LOG_DIR=/logs \
    SAMPLE_ID_FILE=/data/meta/sample_ids.txt \
    ID_COLUMNS=sample_id,subject_id,participant_id,iid,fid,id \
    MIN_CELL=5 \
    ALLOWED_HOSTS=airlock-stats:8000

LABEL airlock.stats.auth=project-v1 airlock.stats.numeric=minimum-v1
EXPOSE 8000
CMD ["python", "server.py"]
