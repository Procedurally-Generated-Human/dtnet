FROM ubuntu:20.04

ENV DEBIAN_FRONTEND=noninteractive
WORKDIR /opt

# --------------------------------------------------
# Base system + networking + Mininet + OVS + FRR
# (v2: traceroute + GStreamer + Caddy prerequisites now baked in,
#  replacing the former runtime install step)
# --------------------------------------------------
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates curl wget git unzip gnupg \
    debian-keyring debian-archive-keyring apt-transport-https \
    build-essential make \
    python3 python3-pip python3-venv \
    net-tools iproute2 iputils-ping tcpdump traceroute \
    mininet \
    openvswitch-switch openvswitch-testcontroller \
    frr frr-pythontools \
    ethtool \
    apache2 \
    sudo \
    gstreamer1.0-tools \
    gstreamer1.0-plugins-base \
    gstreamer1.0-plugins-good \
    gstreamer1.0-plugins-bad \
    gstreamer1.0-plugins-ugly \
    gstreamer1.0-libav \
    python3-gst-1.0 \
    gir1.2-gstreamer-1.0 \
    && rm -rf /var/lib/apt/lists/*

# --------------------------------------------------
# DASH content (served by Caddy from /var/www/html)
# Tears of Steel 4 s VoD + Big Buck Bunny 2 s low-latency, up to 1080p (~3 GB),
# copied from ./webroot. If you don't have that folder yet, run ./get_videos.sh
# first (fetches it from the UCC MISL dataset). .dockerignore keeps the unused
# 4K ladders and wget leftovers out. Placed early so later code/tooling changes
# don't invalidate this big layer.
# --------------------------------------------------
COPY webroot /var/www/html

# --------------------------------------------------
# Caddy (official repo) — HTTPS/HTTP3 server for the DASH content
# --------------------------------------------------
RUN curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' \
        | gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg && \
    curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' \
        | tee /etc/apt/sources.list.d/caddy-stable.list && \
    apt-get update && apt-get install -y --no-install-recommends caddy && \
    rm -rf /var/lib/apt/lists/*

# FRR daemons are usually here on Ubuntu
ENV PATH="/usr/lib/frr:${PATH}"

# Mininet expects `python` to exist
RUN ln -sf /usr/bin/python3 /usr/bin/python

# --------------------------------------------------
# Enable FRR daemons we commonly need
# (ipmininet will spawn them, but we enable defaults anyway)
# --------------------------------------------------
RUN sed -i 's/^zebra=no/zebra=yes/' /etc/frr/daemons && \
    sed -i 's/^ospfd=no/ospfd=yes/' /etc/frr/daemons && \
    sed -i 's/^ospf6d=no/ospf6d=yes/' /etc/frr/daemons

# Create FRR runtime dirs (FRR expects these)
RUN mkdir -p /var/run/frr /var/log/frr && \
    chown -R frr:frr /var/run/frr /var/log/frr

# --------------------------------------------------
# Apache on 8080 (avoid host port 80 conflicts)
# --------------------------------------------------
RUN sed -i 's/^Listen 80$/Listen 8080/' /etc/apache2/ports.conf && \
    sed -i 's/<VirtualHost \*:80>/<VirtualHost *:8080>/' /etc/apache2/sites-enabled/000-default.conf

# --------------------------------------------------
# Python venv + tooling pins (Ubuntu 20.04 / Py3.8 friendly)
# --------------------------------------------------
RUN python3 -m venv /opt/venv
ENV PATH="/opt/venv/bin:${PATH}"

RUN pip install --no-cache-dir \
    "pip<24" \
    "setuptools<81" \
    wheel

# Python deps pinned to the versions captured from the working v1 image
# (requirements-lock.txt = `pip freeze` of dtnet-ipm-all:v1-backup, minus mininet/ipmininet)
COPY requirements-lock.txt /opt/requirements-lock.txt
RUN pip install --no-cache-dir -r /opt/requirements-lock.txt

# --------------------------------------------------
# Install IPMininet
# --------------------------------------------------
RUN pip install --no-cache-dir --no-use-pep517 \
    git+https://github.com/cnp3/ipmininet.git@v1.1

# GStreamer Python bindings live in the system Python; expose them in the venv
RUN ln -sf /usr/lib/python3/dist-packages/gi /opt/venv/lib/python3.8/site-packages/gi

# --------------------------------------------------
# goDASH + goDASHbed (kept OUTSIDE /opt/scripts so mounts won't hide them)
# --------------------------------------------------
ARG GO_VERSION=1.17.8
RUN wget -q https://dl.google.com/go/go${GO_VERSION}.linux-amd64.tar.gz && \
    tar -C /usr/local -xzf go${GO_VERSION}.linux-amd64.tar.gz && \
    rm go${GO_VERSION}.linux-amd64.tar.gz

ENV GOROOT=/usr/local/go
ENV PATH="${PATH}:${GOROOT}/bin"

# goDASH client: our fork of uccmisl/godash v2.4.0 (libraries/godash in the repo).
# Local changes vs upstream: InsecureSSL=true (Caddy "tls internal" certs),
# cached HTTP client with HTTP/2, and the "lol" rate-adaptation algorithm.
# Built in place so the binary sits next to http/certs/ (needed if useTestbed=on).
COPY libraries/godash /opt/godash
RUN cd /opt/godash && \
    go build -o /opt/godash/godash && \
    ln -sf /opt/godash/godash /usr/local/bin/godash

ARG GODASHBED_VERSION=2.0.5
RUN git clone https://github.com/uccmisl/goDASHbed.git /opt/goDASHbed && \
    cd /opt/goDASHbed && \
    git checkout v${GODASHBED_VERSION}

# --------------------------------------------------
# Expected dirs (mountpoint stays /opt/scripts)
# --------------------------------------------------
RUN mkdir -p /opt/scripts /results

# --------------------------------------------------
# Entrypoint
# --------------------------------------------------
COPY start.sh /start.sh
RUN chmod +x /start.sh

ENTRYPOINT ["/start.sh"]
CMD ["/bin/bash"]
