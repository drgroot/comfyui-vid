# syntax=docker/dockerfile:1
FROM python:3.12-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 \
    NVIDIA_VISIBLE_DEVICES=all NVIDIA_DRIVER_CAPABILITIES=compute,utility
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates ffmpeg libgomp1 && rm -rf /var/lib/apt/lists/*
ARG TORCH_VARIANT=cu128
RUN pip install --index-url https://download.pytorch.org/whl/${TORCH_VARIANT} \
    torch==2.10.0 torchvision==0.25.0

WORKDIR /ComfyUI
ARG COMFYUI_VERSION=0.50.0
ADD https://codeload.github.com/Comfy-Org/ComfyUI/tar.gz/refs/tags/v${COMFYUI_VERSION} /tmp/comfy.tar.gz
RUN tar xzf /tmp/comfy.tar.gz --strip-components=1 && rm /tmp/comfy.tar.gz && \
    sed -i -e "/^comfyui-workflow-templates==/d" -e "/^comfyui-embedded-docs==/d" requirements.txt && \
    pip install -r requirements.txt runpod==1.12.0 && pip check

ARG DRAMA3_REV=cb44d7cbbe80f51611153579df58da69ee9dc01f
ADD https://codeload.github.com/PedroMarinhoDev/ComfyUI-Drama3/tar.gz/${DRAMA3_REV} /tmp/drama3.tar.gz
RUN mkdir custom_nodes/ComfyUI-Drama3 && \
    tar xzf /tmp/drama3.tar.gz --strip-components=1 -C custom_nodes/ComfyUI-Drama3 && rm /tmp/drama3.tar.gz

WORKDIR /worker
COPY worker.py workflows.py ./
CMD ["python", "-u", "worker.py"]
