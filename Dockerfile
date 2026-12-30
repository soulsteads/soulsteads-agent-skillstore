FROM docker.io/library/rust:1.100.0-trixie@sha256:223cc32ddca8f3ee90c436dbc94b6b5f052ea7f9653c5201e9612f08ad7d21b8 AS build
WORKDIR /src
COPY rust/Cargo.toml rust/Cargo.lock ./
COPY rust/src/ src/
COPY src/skillstore/web_assets/ web_assets/
COPY src/skillstore/sync_sql/ sync_sql/
COPY plugins/skillstore-sync/__init__.py plugins/skillstore-sync/plugin.yaml plugins/skillstore-sync/sync.py host_plugins/hermes/
COPY integrations/openclaw/skillstore-sync/index.js integrations/openclaw/skillstore-sync/openclaw.plugin.json integrations/openclaw/skillstore-sync/package.json host_plugins/openclaw/
RUN cargo build --release --locked --bin skillstore-rust

FROM docker.io/library/debian:trixie-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0
LABEL org.opencontainers.image.source="https://github.com/soulsteads/soulsteads-agent-skillstore"
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates git tini \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 app \
    && useradd --uid 10001 --gid 10001 --home-dir /data/home --no-create-home app \
    && install -d -m 0700 -o 10001 -g 10001 /data /data/home
COPY LICENSE NOTICE /usr/share/doc/soulsteads-agent-skillstore/
COPY --from=build /src/target/release/skillstore-rust /opt/skillstore/bin/soulsteads-skillstore
RUN chmod 0755 /opt/skillstore/bin/soulsteads-skillstore && ln -s soulsteads-skillstore /opt/skillstore/bin/skillstore
ENV HOME=/data/home SKILLSTORE_STORE=/data/registry PATH=/opt/skillstore/bin:$PATH
USER 10001:10001
WORKDIR /data
EXPOSE 8765
ENTRYPOINT ["/usr/bin/tini", "--", "/opt/skillstore/bin/soulsteads-skillstore"]
CMD ["--help"]
