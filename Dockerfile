# syntax=docker/dockerfile:1
# PyTorch wheels provide CUDA/cuDNN. Avoid a second copy in the OS image.
FROM ubuntu:24.04 AS runtime-base

ENV DEBIAN_FRONTEND=noninteractive \
    COMFYUI_DIR=/ComfyUI \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    VIRTUAL_ENV=/opt/venv \
    PATH="/opt/venv/bin:${PATH}" \
    NVIDIA_VISIBLE_DEVICES=all \
    NVIDIA_DRIVER_CAPABILITIES=compute,utility

RUN apt-get update && \
    apt-get install -y --no-install-recommends \
        ca-certificates curl ffmpeg git tmux libgl1 libglib2.0-0 \
        libgomp1 python3 python3-venv && \
    rm -rf /var/lib/apt/lists/*

# Install only prebuilt CUDA wheels here, with no compiler toolchain.
FROM runtime-base AS torch-runtime
COPY constraints.txt /build/constraints.txt
ENV PIP_CONSTRAINT=/build/constraints.txt
RUN python3 -m venv "$VIRTUAL_ENV" && \
    python3 -m pip install --upgrade pip setuptools wheel && \
    python3 -m pip install --index-url https://download.pytorch.org/whl/cu128 \
        torch==2.8.0 torchvision==0.23.0

FROM torch-runtime AS builder
RUN apt-get update && \
    apt-get install -y --no-install-recommends build-essential python3-dev pkg-config unzip && \
    rm -rf /var/lib/apt/lists/* && \
    curl -fsSL https://rclone.org/install.sh | bash

COPY nodes.lock install_nodes.py requirements-image.txt /build/
# Build wheels (including SAM2) off the runtime filesystem. Disable its optional
# CUDA extension: this image has no CUDA compiler; PyTorch operations still use GPU.
ENV SAM2_BUILD_CUDA=0
RUN python3 /build/install_nodes.py && \
    python3 -m pip wheel --no-build-isolation --extra-index-url https://download.pytorch.org/whl/cu128 --wheel-dir /wheels -r /build/requirements-all.txt && \
    python3 /build/install_nodes.py --wheel-requirements && \
    find /ComfyUI -type d -name .git -prune -exec rm -rf {} +

FROM torch-runtime AS runtime
WORKDIR /
COPY --from=builder /usr/bin/rclone /usr/bin/rclone
COPY --from=builder /ComfyUI /ComfyUI
# Bind wheels only during installation: neither build tools nor wheel archives
# become downloadable runtime layers. Keep PyTorch's large layer independent.
RUN --mount=type=bind,from=builder,source=/wheels,target=/wheels \
    python3 -m pip install --no-index --find-links=/wheels -r /wheels/requirements.txt && \
    python3 -m pip check

# Explicit copies prevent workflows, test fixtures and local assets bloating pulls.
COPY entrypoint.sh workspace_sync_server.py /
# Keep all repository Python utilities available with their local imports.
COPY *.py nodes.lock requirements-image.txt constraints.txt /opt/comfyui-tools/
COPY extra_model_paths.yaml /ComfyUI/extra_model_paths.yaml
RUN chmod +x /entrypoint.sh

CMD ["/entrypoint.sh"]
