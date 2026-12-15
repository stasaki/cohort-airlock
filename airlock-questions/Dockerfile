# airlock-questions image. Build from the repository root (airlock_core/ is shared with other airlocks):
#   podman build -t localhost/airlock-questions -f airlock-questions/Dockerfile .
# rocker/r-ver pins R and installs packages from a Posit Package Manager snapshot dated for that R release, so
# a rebuild gets the same package versions. The engine hash includes R's and the packages' versions, so a
# rebuild with other versions starts a new cache (results are never mixed).
FROM docker.io/rocker/r-ver:4.4.2

# Python for the MCP server; libssl-dev, libnlopt-dev and cmake only for packages built from source (arm64)
RUN apt-get update && apt-get install -y --no-install-recommends \
      python3 python3-venv tzdata libssl-dev libnlopt-dev cmake \
    && rm -rf /var/lib/apt/lists/*
RUN install2.r --error --skipinstalled jsonlite openssl survival MASS lme4 \
    && Rscript -e 'for (p in c("jsonlite","openssl","survival","MASS","lme4")) stopifnot(requireNamespace(p))'

WORKDIR /app
COPY airlock-questions/requirements.txt .
RUN python3 -m venv /opt/venv && /opt/venv/bin/pip install --no-cache-dir -r requirements.txt
COPY airlock_core/ ./airlock_core/
COPY config/profiles/ ./profiles/
COPY config/registries/ ./registries/
COPY airlock-questions/server.py airlock-questions/export_ledger.py ./
COPY airlock-questions/questions/ ./questions/
COPY airlock-questions/r/ ./r/
COPY airlock-questions/registry/ ./registry/

# Site settings (PRIVACY_PROFILE, QUESTIONS_REGISTRY, QUESTIONS_SOURCE_DIR, TZ, ID_COLUMNS, ...) are passed at run
# time by lab.sh; see docs/configuration.md.
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONPATH=/app \
    DATA_ROOT=/data \
    TZ=UTC \
    SAMPLE_ID_FILE=/data/meta/sample_ids.txt \
    ID_COLUMNS=sample_id,subject_id,participant_id,iid,fid,id \
    QUESTIONS_STATE_DIR=/state \
    ALLOWED_HOSTS=airlock-questions:8000

EXPOSE 8000
CMD ["python", "server.py"]
