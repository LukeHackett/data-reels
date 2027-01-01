FROM ghcr.io/astral-sh/uv:0.14.0 AS uv

FROM public.ecr.aws/amazonlinux/amazonlinux:2023 AS ffmpeg
ARG FFMPEG_ARCHIVE=ffmpeg-n9.1-70-g8012bd6348-linuxarm64-lgpl-9.1.tar.xz
ARG FFMPEG_SHA256=24c9642b4c44511ea8ad638317e396bef1d4c6adcdea42484059e910de3051bc
ARG FFMPEG_URL=https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/autobuild-2026-12-31-12-43/${FFMPEG_ARCHIVE}
RUN dnf install -y --setopt=install_weak_deps=False \
        ca-certificates \
        curl-minimal \
        tar \
        xz \
    && dnf clean all \
    && rm -rf /var/cache/dnf \
    && curl --fail --location --silent --show-error \
        --proto '=https' --proto-redir '=https' --tlsv1.2 \
        --output "/tmp/${FFMPEG_ARCHIVE}" "${FFMPEG_URL}" \
    && printf '%s  %s\n' "${FFMPEG_SHA256}" "/tmp/${FFMPEG_ARCHIVE}" | sha256sum -c - \
    && mkdir -p /opt/ffmpeg \
    && tar -xJf "/tmp/${FFMPEG_ARCHIVE}" -C /opt/ffmpeg --strip-components=1 \
    && chmod 0755 /opt/ffmpeg/bin/ffmpeg /opt/ffmpeg/bin/ffprobe \
    && test -x /opt/ffmpeg/bin/ffmpeg \
    && test -x /opt/ffmpeg/bin/ffprobe \
    && test -s /opt/ffmpeg/LICENSE.txt \
    && rm -f "/tmp/${FFMPEG_ARCHIVE}"

FROM public.ecr.aws/lambda/python:3.15-arm64 AS builder

ENV UV_COMPILE_BYTECODE=1
ENV UV_NO_INSTALLER_METADATA=1
ENV UV_LINK_MODE=copy

WORKDIR /build

COPY pyproject.toml uv.lock README.md LICENSE ./

RUN --mount=from=uv,source=/uv,target=/bin/uv \
    --mount=type=cache,target=/root/.cache/uv \
    uv export --frozen --no-dev --no-emit-workspace -o requirements.txt && \
    uv pip install --target /var/task -r requirements.txt

FROM public.ecr.aws/lambda/python:3.15-arm64

ENV MPLBACKEND=Agg
ENV MPLCONFIGDIR=/tmp/matplotlib

COPY --from=ffmpeg /opt/ffmpeg/bin/ffmpeg /usr/local/bin/ffmpeg
COPY --from=ffmpeg /opt/ffmpeg/bin/ffprobe /usr/local/bin/ffprobe
COPY --from=ffmpeg /opt/ffmpeg/LICENSE.txt /usr/local/share/licenses/ffmpeg/LICENSE.txt

COPY --from=builder /var/task /var/task
COPY src/datareels /var/task/datareels
