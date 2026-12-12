# syntax=docker/dockerfile:1
ARG BASE_IMAGE=ubuntu@sha256:008173c23f95b170204355c12626cb5a965d779a7e1283b09e9cffbb1bf33ca3
FROM scratch AS archives
ADD https://zenodo.org/api/records/21358014/files/solver-WMaxCDCL2026.zip/content /solver-WMaxCDCL2026.zip
ADD https://zenodo.org/api/records/21358014/files/solver-CASHWMaxSAT.zip/content /solver-CASHWMaxSAT.zip
ADD https://zenodo.org/api/records/21358014/files/solver-UWrMaxSAT-2026.zip/content /solver-UWrMaxSAT-2026.zip

FROM --platform=$BUILDPLATFORM ubuntu@sha256:008173c23f95b170204355c12626cb5a965d779a7e1283b09e9cffbb1bf33ca3 AS unpack
RUN apt-get update && apt-get install -y --no-install-recommends unzip && rm -rf /var/lib/apt/lists/*
WORKDIR /archives
COPY SHA256SUMS .
COPY --from=archives /solver-WMaxCDCL2026.zip /solver-CASHWMaxSAT.zip /solver-UWrMaxSAT-2026.zip ./
RUN sha256sum -c SHA256SUMS \
    && mkdir -p /solvers/bin /solvers/share/maxsat \
    && unzip -p solver-WMaxCDCL2026.zip WMaxCDCL2026/bin/wmaxcdcl_static > /solvers/bin/wmaxcdcl-2026 \
    && unzip -p solver-WMaxCDCL2026.zip WMaxCDCL2026/bin/open-wbo > /solvers/bin/open-wbo-mse2026 \
    && unzip -p solver-CASHWMaxSAT.zip CASHWMaxSAT/bin/cashwmaxsat > /solvers/bin/cashwmaxsat-2026 \
    && unzip -p solver-UWrMaxSAT-2026.zip UWrMaxSAT-2026/bin/uwrmaxsat > /solvers/bin/uwrmaxsat-2026 \
    && unzip -p solver-UWrMaxSAT-2026.zip UWrMaxSAT-2026/code/uwrmaxsat/LICENSE > /solvers/share/maxsat/UWrMaxSAT-LICENSE \
    && unzip -p solver-WMaxCDCL2026.zip WMaxCDCL2026/code/LICENSE > /solvers/share/maxsat/WMaxCDCL-LICENSE \
    && unzip -p solver-CASHWMaxSAT.zip CASHWMaxSAT/code/cashwmaxsat/LICENSE > /solvers/share/maxsat/CASHWMaxSAT-LICENSE \
    && chmod 0755 /solvers/bin/*

FROM ${BASE_IMAGE}
ARG TARGETARCH
RUN test "$TARGETARCH" = amd64
COPY --from=unpack /solvers/ /usr/local/
LABEL org.opencontainers.image.description="MaxSAT Evaluation 2026 tools for CLAASP benchmarking" \
      org.opencontainers.image.source="https://github.com/peacker/claasp_solvers_benchmarks"
