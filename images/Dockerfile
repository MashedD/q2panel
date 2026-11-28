# One image with the engine and every mod, built on the VPS by the agent.
# The panel passes the resolved commits as build args; the image tag is a hash of
# them and of this file, so a new commit means a new image.
ARG DEBIAN_BASE=debian:bookworm-slim

FROM ${DEBIAN_BASE} AS build
ARG Q2PRO_COMMIT
ARG Q2ADMIN_COMMIT
ARG OPENTDM_COMMIT
ARG OPENFFA_COMMIT
ARG Q2PRO_REPO=https://github.com/MashedD/q2pro.git
ARG Q2ADMIN_REPO=https://github.com/MashedD/q2admin.git
ARG OPENTDM_REPO=https://github.com/MashedD/opentdm.git
ARG OPENFFA_REPO=https://github.com/MashedD/openffa.git

RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential ca-certificates git meson ninja-build \
        zlib1g-dev pkg-config libcurl4-openssl-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /src

# q2pro's version.py runs "git describe", so q2pro is fetched with history and
# release tags but without old file contents (treeless clone). The others only
# need the pinned commit.
RUN set -eux; \
    check() { test "$(printf '%s' "$2" | wc -c)" -eq 40; case "$2" in *[!0-9a-f]*) echo "bad commit for $1" >&2; exit 1 ;; esac; }; \
    fetch() { check "$1" "$3"; git init -q "$1"; git -C "$1" remote add origin "$2"; \
        git -C "$1" fetch -q --no-tags --depth 1 origin "$3"; git -C "$1" checkout -q --detach FETCH_HEAD; \
        test "$(git -C "$1" rev-parse HEAD)" = "$3"; }; \
    fetch_tags() { check "$1" "$3"; git init -q "$1"; git -C "$1" remote add origin "$2"; \
        git -C "$1" config remote.origin.promisor true; git -C "$1" config remote.origin.partialclonefilter tree:0; \
        git -C "$1" fetch -q --no-tags --filter=tree:0 origin "$3" 'refs/tags/v*:refs/tags/v*'; \
        git -C "$1" checkout -q --detach "$3"; test "$(git -C "$1" rev-parse HEAD)" = "$3"; }; \
    fetch_tags q2pro "$Q2PRO_REPO" "$Q2PRO_COMMIT"; \
    fetch q2admin "$Q2ADMIN_REPO" "$Q2ADMIN_COMMIT"; \
    fetch opentdm "$OPENTDM_REPO" "$OPENTDM_COMMIT"; \
    fetch openffa "$OPENFFA_REPO" "$OPENFFA_COMMIT"

# packetdup-hack: players with packet loss can ask for duplicate packets ('packetdup N',
# up to sv_packetdup_hack). Off by default in Q2PRO, so it must be enabled here.
RUN meson setup q2pro/builddir q2pro --buildtype=release -Dsystem-wide=false -Danticheat-server=true -Dpacketdup-hack=true \
    && meson compile -C q2pro/builddir \
    && strip --strip-unneeded q2pro/builddir/gamex86_64.so q2pro/builddir/q2proded
RUN make -C q2admin -j"$(nproc)" && strip --strip-unneeded q2admin/gamex86_64-q2admin-*.so
RUN make -C opentdm -j"$(nproc)" && strip --strip-unneeded opentdm/gamex86_64.so
RUN make -C openffa -j"$(nproc)" && strip --strip-unneeded openffa/gamex86_64.so

RUN mkdir -p /out/baseq2 /out/opentdm /out/openffa \
    && cp q2pro/builddir/q2proded /out/q2proded \
    && cp q2pro/builddir/gamex86_64.so /out/baseq2/gamex86_64.so \
    && cp q2admin/gamex86_64-q2admin-*.so /out/opentdm/gamex86_64.so \
    && cp opentdm/gamex86_64.so /out/opentdm/gamex86_64-opentdm.so \
    && cp openffa/gamex86_64.so /out/openffa/gamex86_64.so

FROM ${DEBIAN_BASE}
RUN apt-get update \
    && apt-get install -y --no-install-recommends bash ca-certificates zlib1g libcurl4 \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 quake2 \
    && useradd --uid 10001 --gid quake2 --home-dir /q2pro-server --create-home --shell /usr/sbin/nologin quake2
WORKDIR /q2pro-server
COPY --from=build --chown=quake2:quake2 /out/ ./
RUN mkdir -p baseq2 opentdm/logs opentdm/demos openffa/logs openffa/demos openffa/highscores \
    && chown -R quake2:quake2 /q2pro-server
USER quake2
