# The Linux of GitHub's ubuntu-latest runner, for scripts/ci-local.py: Ubuntu 24.04, Node.js of the major in ci.yml,
# Claude Code of the version ci.yml pins, Meld, WebKit2GTK, markdown-it, and Xvfb, as an unprivileged user "runner".
ARG NODE=22
FROM node:${NODE}-bookworm-slim AS node
FROM ubuntu:24.04
RUN apt-get update -q && DEBIAN_FRONTEND=noninteractive apt-get install -yq \
      python3 git meld xvfb xauth gir1.2-webkit2-4.1 python3-markdown-it \
 && rm -rf /var/lib/apt/lists/*
COPY --from=node /usr/local/bin/node /usr/local/bin/
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm
ARG CLAUDE_CODE
RUN npm install --global "@anthropic-ai/claude-code@${CLAUDE_CODE}"
RUN useradd -m runner
USER runner
WORKDIR /home/runner
