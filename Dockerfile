FROM ghcr.io/astral-sh/uv:0.14.0 AS uv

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

COPY --from=builder /var/task /var/task
COPY src/datareels /var/task/datareels
