# Reproducible cross-build for tv-replay (armv7 webOS).
FROM ubuntu:24.04
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential cmake git ca-certificates curl pkg-config file \
    && rm -rf /var/lib/apt/lists/*
ARG TOOLCHAIN_URL=https://github.com/openlgtv/buildroot-nc4/releases/download/webos-b17b4cc/arm-webos-linux-gnueabi_sdk-buildroot.tar.gz
ARG TOOLCHAIN_SHA256=1f69af43caac4b6898d8f0323c975be60af04abdd1e1c144773072b28c961c20
RUN curl -fsSL -o /tmp/tc.tar.gz "$TOOLCHAIN_URL" \
    && echo "$TOOLCHAIN_SHA256  /tmp/tc.tar.gz" | sha256sum -c - \
    && tar xf /tmp/tc.tar.gz -C /opt && rm /tmp/tc.tar.gz \
    && /opt/arm-webos-linux-gnueabi_sdk-buildroot/relocate-sdk.sh
ENV PATH=/opt/arm-webos-linux-gnueabi_sdk-buildroot/bin:$PATH
WORKDIR /work
CMD ["scripts/build.sh"]
