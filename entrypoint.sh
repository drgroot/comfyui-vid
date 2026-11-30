#!/bin/bash

# Exit immediately if a command exits with a non-zero status.
set -e

export COMFYUI_DIR="${COMFYUI_DIR:-/ComfyUI}"
COMFYUI_SYNC_SERVER_HOST="${COMFYUI_SYNC_SERVER_HOST:-0.0.0.0}"
COMFYUI_SYNC_SERVER_PORT="${COMFYUI_SYNC_SERVER_PORT:-8189}"
COMFYUI_SYNC_SERVER_ENABLED="${COMFYUI_SYNC_SERVER_ENABLED:-1}"
MODEL_LINKER="$(dirname "$0")/workspace_sync_server.py"

python3 "$MODEL_LINKER" --link-models
if [ "${COMFYUI_SYNC_SERVER_ENABLED}" = "1" ] || [ "${COMFYUI_SYNC_SERVER_ENABLED}" = "true" ]; then
    python3 "$MODEL_LINKER" &
    echo "Started model availability server on ${COMFYUI_SYNC_SERVER_HOST}:${COMFYUI_SYNC_SERVER_PORT}" >&2
fi

comfyui_args=(--listen)
if [ "${COMFYUI_DISABLE_CUDA_MALLOC:-1}" = "1" ] || [ "${COMFYUI_DISABLE_CUDA_MALLOC}" = "true" ]; then
    comfyui_args+=(--disable-cuda-malloc)
fi
if [ "${COMFYUI_USE_SAGE_ATTENTION:-auto}" = "auto" ]; then
    if python3 -c "import importlib.util; raise SystemExit(0 if importlib.util.find_spec('sageattention') else 1)"; then
        comfyui_args+=(--use-sage-attention)
    fi
elif [ "${COMFYUI_USE_SAGE_ATTENTION}" = "1" ] || [ "${COMFYUI_USE_SAGE_ATTENTION}" = "true" ]; then
    comfyui_args+=(--use-sage-attention)
fi

if [ "${COMFYUI_FORCE_CPU:-auto}" = "auto" ]; then
    if ! python3 -c "import torch; raise SystemExit(0 if torch.cuda.is_available() else 1)"; then
        comfyui_args+=(--cpu)
    fi
elif [ "${COMFYUI_FORCE_CPU}" = "1" ] || [ "${COMFYUI_FORCE_CPU}" = "true" ]; then
    comfyui_args+=(--cpu)
fi

exec python3 "$COMFYUI_DIR/main.py" "${comfyui_args[@]}"
