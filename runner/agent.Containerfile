# Coding agents (Claude Code, Codex, Antigravity CLI) on top of a project's runner image, so they test code
# on the project's dummy data in the runner's environment (plus a few tools). Built by: lab.sh build <project>
# The runner image holds no data. The agents are installed under /opt/agents and /usr/local/bin; at run time
# HOME is a private folder for this project and mode, mounted at /agent-home.
ARG BASE
FROM ${BASE}
ARG AGENTS="claude codex agy"
USER root
# procps: Codex runs its app server in the background and checks it with ps.
# python3: for the agents' own tools (quick checks, JSON); analysis code in Python needs it in the runner too.
RUN if command -v apt-get >/dev/null; then \
      apt-get update && apt-get install -y --no-install-recommends curl ca-certificates git tar procps python3 \
      && rm -rf /var/lib/apt/lists/*; \
    elif command -v dnf >/dev/null; then dnf install -y curl ca-certificates git tar procps-ng python3 && dnf clean all; \
    fi
ENV HOME=/opt/agents
RUN case " $AGENTS " in *" claude "*) curl -fsSL https://claude.ai/install.sh | bash ;; esac
# Codex: the full package (codex plus the helpers it runs next to itself: codex-code-mode-host for tool
# calls, codex-exec-server, bwrap, rg). The bare codex binary alone fails on MCP tool calls.
RUN case " $AGENTS " in *" codex "*) \
      a=$(uname -m) && mkdir -p /opt/codex && \
      curl -fsSL "https://github.com/openai/codex/releases/latest/download/codex-package-$a-unknown-linux-musl.tar.gz" \
      | tar -xz -C /opt/codex && ln -s /opt/codex/bin/codex /usr/local/bin/codex && \
      test -x /opt/codex/bin/codex-code-mode-host ;; esac
RUN case " $AGENTS " in *" agy "*) curl -fsSL https://antigravity.google/cli/install.sh | bash ;; esac
# gh (GitHub CLI), the latest release: read-only GitHub for agents started with --secret github=FILE. The
# wrapper gives gh the token from /run/secrets/github; lab.sh sets up git for the same token.
RUN a=$(uname -m) && case $a in x86_64) a=amd64 ;; aarch64) a=arm64 ;; esac && \
    v=$(curl -fsSL -o /dev/null -w '%{url_effective}' https://github.com/cli/cli/releases/latest) && v=${v##*/v} && \
    mkdir -p /opt/gh && \
    curl -fsSL "https://github.com/cli/cli/releases/download/v$v/gh_${v}_linux_$a.tar.gz" \
    | tar -xz -C /opt/gh --strip-components=1 && /opt/gh/bin/gh --version
COPY agent-gh.sh /usr/local/bin/gh
RUN chmod 755 /usr/local/bin/gh
ENV PATH=/opt/agents/.local/bin:${PATH} \
    HOME=/agent-home \
    DISABLE_AUTOUPDATER=1
RUN for a in $AGENTS gh; do command -v "$a" >/dev/null || { echo "$a was not installed" >&2; exit 1; }; done
WORKDIR /projects
