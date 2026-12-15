# The general RStudio (`lab.sh rstudio up`): a file browser and workbench for the whole server, for people.
# It sees Projects, Data and Resource read-write, like your own shell, so it must not hold coding agents:
# no Claude Code, Codex or Antigravity here (they reach data only through airlock-stats: lab.sh claude <project>).
# Built by: lab.sh rstudio build
FROM docker.io/rocker/ml:4

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y \
      less vim cmake libbz2-dev python3-venv openssh-client curl pandoc tabix zstd parallel unzip \
    && apt-get clean && rm -rf /var/lib/apt/lists/*

# GitHub CLI
RUN curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg \
      -o /usr/share/keyrings/githubcli-archive-keyring.gpg && \
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" \
      > /etc/apt/sources.list.d/github-cli.list && \
    apt-get update && apt-get install -y gh && apt-get clean && rm -rf /var/lib/apt/lists/*

# rclone (cloud storage sync)
RUN curl -fsSL https://rclone.org/install.sh | bash

# PLINK 1.9 and PLINK 2. PLINK 2 removes old builds: if the download fails, take the current link from
# https://www.cog-genomics.org/plink/2.0/ (Linux AVX2, alpha).
RUN curl -fsSL https://s3.amazonaws.com/plink1-assets/plink_linux_x86_64_20250819.zip -o /tmp/plink1.zip && \
    unzip /tmp/plink1.zip plink -d /usr/local/bin/ && chmod +x /usr/local/bin/plink && rm /tmp/plink1.zip
RUN curl -fsSL https://s3.amazonaws.com/plink2-assets/alpha7/plink2_linux_avx2_20261107.zip -o /tmp/plink2.zip && \
    unzip /tmp/plink2.zip plink2 -d /usr/local/bin/ && chmod +x /usr/local/bin/plink2 && rm /tmp/plink2.zip

# tensorQTL (GPU) in its own venv, used by reticulate
RUN python3 -m venv /opt/tensorqtl-env && \
    /opt/tensorqtl-env/bin/pip install --upgrade pip && \
    /opt/tensorqtl-env/bin/pip install torch --index-url https://download.pytorch.org/whl/cu118 && \
    /opt/tensorqtl-env/bin/pip install tensorqtl pandas-plink
RUN echo 'RETICULATE_PYTHON=/opt/tensorqtl-env/bin/python' >> /usr/local/lib/R/etc/Renviron

CMD ["/init"]
