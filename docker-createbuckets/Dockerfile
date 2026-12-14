FROM ubuntu:resolute

SHELL ["/bin/bash", "-o", "pipefail", "-c"]

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    python3 \
    && rm -rf /var/lib/apt/lists/*

RUN update-ca-certificates
# TARGETARCH is automatically set by builtkit to `amd64` or `arm64`
ARG TARGETARCH
RUN curl -L https://github.com/rustfs/cli/releases/download/v0.1.12/rustfs-cli-linux-${TARGETARCH}-gnu-v0.1.12.tar.gz | tar -xz -C /usr/bin rc
RUN chmod +x /usr/bin/rc

COPY ./createbuckets.py /createbuckets.py
RUN chmod +x /createbuckets.py

ENTRYPOINT ["/createbuckets.py"]
