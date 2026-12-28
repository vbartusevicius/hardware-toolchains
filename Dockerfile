# syntax=docker/dockerfile:1
# Toolchain images for the hardware projects. One stage per image:
#   eda       KiCad, SKiDL, ngspice, KiCadRoutingTools (placer), fastroute (router), JLC2KiCadLib
#   cad       CadQuery, VTK, trimesh
#   firmware  PlatformIO, g++ with sanitizers, clang-format/clang-tidy
#
# All share `base`: Debian 13 pinned by digest, with every apt suite pinned to one
# snapshot.debian.org timestamp. The same commit therefore builds the same packages
# next year. To take Debian updates, move DEBIAN_SNAPSHOT (see README, "Updating").

FROM debian:trixie-slim@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979 AS base
ARG DEBIAN_SNAPSHOT=20261225T143819Z
SHELL ["/bin/bash", "-euo", "pipefail", "-c"]
# Old snapshots have expired Release files; their signatures are still checked.
RUN rm -f /etc/apt/sources.list.d/debian.sources; \
    for suite in trixie trixie-updates trixie-backports; do \
        echo "deb http://snapshot.debian.org/archive/debian/${DEBIAN_SNAPSHOT}/ ${suite} main"; \
    done > /etc/apt/sources.list.d/snapshot.list; \
    echo "deb http://snapshot.debian.org/archive/debian-security/${DEBIAN_SNAPSHOT}/ trixie-security main" \
        >> /etc/apt/sources.list.d/snapshot.list; \
    printf '%s\n' 'Acquire::Check-Valid-Until "false";' 'Acquire::Retries "5";' 'Acquire::http::Timeout "60";' \
        'APT::Install-Recommends "false";' 'APT::Install-Suggests "false";' > /etc/apt/apt.conf.d/99toolchain; \
    apt-get update; \
    DEBIAN_FRONTEND=noninteractive apt-get install -y ca-certificates curl git python3 python3-venv; \
    rm -rf /var/lib/apt/lists/*; \
    # The repository is mounted from the host and often has another owner.
    git config --system --add safe.directory '*'; \
    # `bash -l` resets PATH from /etc/profile, so repeat it there.
    echo 'export PATH=/opt/venv/bin:$PATH' > /etc/profile.d/toolchain.sh; \
    # A home that also works with `docker run --user <any uid>`.
    install -d -m 1777 /home/tool
ENV HOME=/home/tool \
    LANG=C.UTF-8 \
    MPLBACKEND=Agg \
    PATH=/opt/venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
WORKDIR /work
# Projects pass one shell command string: docker compose run --rm eda "python3 build.py && pytest"
ENTRYPOINT ["/bin/bash", "-c"]


# ---- fastroute: release binary checked against its published SHA-256 -------------
FROM base AS fastroute
SHELL ["/bin/bash", "-euo", "pipefail", "-c"]
ARG TARGETARCH
ARG FASTROUTE_VERSION=0.2.0
ARG FASTROUTE_SHA256_AMD64=12b19baa7d255c9583392e2ee8a44f17e240668c6069948c91b9a507d6328745
ARG FASTROUTE_SHA256_ARM64=22cd2f7eca612b7070dad75b79fe5a289002facc333c5cb18d688089099b912a
RUN case "${TARGETARCH}" in \
        amd64) arch=x64; sum=${FASTROUTE_SHA256_AMD64} ;; \
        arm64) arch=arm64; sum=${FASTROUTE_SHA256_ARM64} ;; \
        *) echo "unsupported architecture: ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    name="fastroute-${FASTROUTE_VERSION}-linux-${arch}"; \
    curl -fsSL --retry 5 -o /tmp/fastroute.tar.gz \
        "https://github.com/parisxmas/fastroute/releases/download/v${FASTROUTE_VERSION}/${name}.tar.gz"; \
    echo "${sum}  /tmp/fastroute.tar.gz" | sha256sum -c -; \
    tar -xzf /tmp/fastroute.tar.gz -C /tmp; \
    install -D -m 755 "/tmp/${name}/fastroute" /out/usr/local/bin/fastroute; \
    install -D -m 644 -t /out/usr/share/doc/fastroute "/tmp/${name}/LICENSE" "/tmp/${name}/NOTICE"


# ---- KiCadRoutingTools: source at one commit; git checks the content against it ----
FROM base AS krt
SHELL ["/bin/bash", "-euo", "pipefail", "-c"]
ARG KRT_VERSION=0.25.2
ARG KRT_COMMIT=c2cd38ec5c0e0073ef5db7dda5ad8c9afa426265
RUN apt-get update; \
    DEBIAN_FRONTEND=noninteractive apt-get install -y cargo gcc libc6-dev python3-dev; \
    rm -rf /var/lib/apt/lists/*
WORKDIR /src
RUN git init -q; \
    git fetch -q --depth 1 https://github.com/drandyhaas/KiCadRoutingTools.git "${KRT_COMMIT}"; \
    git checkout -q FETCH_HEAD; \
    [ "$(tr -d '[:space:]' < VERSION)" = "${KRT_VERSION}" ]; \
    # Cargo.lock holds the checksum of every crate; --locked refuses anything else.
    cargo build --release --locked --manifest-path rust_router/Cargo.toml; \
    skill=.claude/skills/plan-pcb-placement/scripts; \
    install -d /out/opt/krt/rust_router "/out/opt/krt/${skill}"; \
    cp -R LICENSE VERSION requirements.txt py_placer py_router py_tools /out/opt/krt/; \
    cp "${skill}"/*.py "/out/opt/krt/${skill}/"; \
    install -m 755 rust_router/target/release/libgrid_router.so /out/opt/krt/rust_router/grid_router.so


FROM base AS eda
# These versions must exist together in DEBIAN_SNAPSHOT.
ARG KICAD_VERSION=10.0.9+dfsg-1~bpo13+1
ARG KICAD_LIBS_VERSION=10.0.9-1~bpo13+1
ARG KICAD_TEMPLATES_VERSION=10.0.0-1~bpo13+1
# The 3D models are by far the largest part, so they get a layer that rarely changes.
RUN apt-get update; \
    DEBIAN_FRONTEND=noninteractive apt-get install -y "kicad-packages3d=${KICAD_LIBS_VERSION}"; \
    rm -rf /var/lib/apt/lists/*
RUN apt-get update; \
    DEBIAN_FRONTEND=noninteractive apt-get install -y \
        "kicad=${KICAD_VERSION}" \
        "kicad-footprints=${KICAD_LIBS_VERSION}" \
        "kicad-symbols=${KICAD_LIBS_VERSION}" \
        "kicad-templates=${KICAD_TEMPLATES_VERSION}" \
        libngspice0 ngspice; \
    rm -rf /var/lib/apt/lists/*
COPY requirements/eda.txt /tmp/requirements.txt
# System site-packages make the distribution's pcbnew module visible in the venv.
RUN python3 -m venv --system-site-packages /opt/venv; \
    pip install --no-cache-dir --require-hashes -r /tmp/requirements.txt; \
    rm /tmp/requirements.txt
# SKiDL and older footprints look the libraries up under several KiCad versions.
ENV KICAD_SYMBOL_DIR=/usr/share/kicad/symbols \
    KICAD9_SYMBOL_DIR=/usr/share/kicad/symbols \
    KICAD10_SYMBOL_DIR=/usr/share/kicad/symbols \
    KICAD9_FOOTPRINT_DIR=/usr/share/kicad/footprints \
    KICAD10_FOOTPRINT_DIR=/usr/share/kicad/footprints \
    KICAD8_3DMODEL_DIR=/usr/share/kicad/3dmodels \
    KICAD9_3DMODEL_DIR=/usr/share/kicad/3dmodels \
    KICAD10_3DMODEL_DIR=/usr/share/kicad/3dmodels
COPY eda/library_tables.py /tmp/library_tables.py
RUN python3 /tmp/library_tables.py; rm -r /tmp/library_tables.py "$HOME/.cache"
COPY --from=fastroute /out/ /
COPY --from=krt /out/ /
COPY --chmod=755 eda/place_board.py /usr/local/bin/place-board
COPY --chmod=755 eda/board.sh /usr/local/bin/board
COPY boardkit/ /opt/venv/lib/python3.13/site-packages/boardkit/


FROM base AS cad
# OpenCascade and VTK load these at import; librsvg turns the SVG drawings into PNG.
RUN apt-get update; \
    DEBIAN_FRONTEND=noninteractive apt-get install -y \
        fonts-dejavu-core libgl1 libglib2.0-0t64 libglu1-mesa libosmesa6 librsvg2-bin \
        libxcursor1 libxext6 libxft2 libxi6 libxinerama1 libxmu6 libxrandr2 libxrender1 libxt6t64 libxxf86vm1; \
    rm -rf /var/lib/apt/lists/*
COPY requirements/cad.txt /tmp/requirements.txt
RUN python3 -m venv /opt/venv; \
    pip install --no-cache-dir --require-hashes -r /tmp/requirements.txt; \
    rm /tmp/requirements.txt
# boardkit.project reads the spec for enclosures too; the modules that need KiCad work only in eda.
COPY boardkit/ /opt/venv/lib/python3.13/site-packages/boardkit/


FROM base AS firmware
RUN apt-get update; \
    DEBIAN_FRONTEND=noninteractive apt-get install -y \
        clang-format-19 clang-tidy-19 g++ libasan8 libubsan1 make; \
    rm -rf /var/lib/apt/lists/*
COPY requirements/firmware.txt /tmp/requirements.txt
RUN python3 -m venv /opt/venv; \
    pip install --no-cache-dir --require-hashes -r /tmp/requirements.txt; \
    rm /tmp/requirements.txt; \
    install -d -m 1777 /opt/platformio
# Compilers and libraries are downloaded per project. Mount a named volume here to keep them.
ENV PLATFORMIO_CORE_DIR=/opt/platformio \
    PLATFORMIO_SETTING_ENABLE_TELEMETRY=no
VOLUME /opt/platformio
