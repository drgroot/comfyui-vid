"""Start the built container on CPU and verify the advertised image, Krea 2 and MiniMax H3 nodes load.

Run inside the image: docker run --rm -i --entrypoint python3 IMAGE - < smoke_image.py
No weights or GPU are required; generation still needs model files and a GPU.
"""

import ast
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
import time
from urllib.error import URLError
from urllib.request import urlopen

import torch

if torch.version.cuda != "12.8":
    raise RuntimeError(f"Expected CUDA 12.8 PyTorch wheels, got {torch.version.cuda}")

# Check the actual runtime binaries and imports used by every bundled Python
# script without executing build helpers or starting a second sync server.
subprocess.run(['rclone', 'version'], check=True)
subprocess.run(['ffmpeg', '-version'], check=True, stdout=subprocess.DEVNULL)
utilities = Path('/opt/comfyui-tools')
sys.path.insert(0, str(utilities))
scripts = sorted(utilities.glob('*.py'))
if not scripts:
    raise RuntimeError('Bundled Python utilities are missing')
for script in scripts:
    tree = ast.parse(script.read_text(), filename=str(script))
    imports = set()
    for statement in ast.walk(tree):
        if isinstance(statement, ast.Import):
            imports.update(alias.name.split('.')[0] for alias in statement.names)
        elif isinstance(statement, ast.ImportFrom) and statement.module and not statement.level:
            imports.add(statement.module.split('.')[0])
    for module in sorted(imports):
        if importlib.util.find_spec(module) is None:
            raise RuntimeError(f'{script.name}: missing Python module {module}')

required = {
    'CheckpointLoaderSimple', 'UNETLoader', 'CLIPLoader', 'VAELoader',
    'VAEEncode', 'VAEDecode', 'KSampler', 'LoraLoader',
    'EmptyFlux2LatentImage', 'ReferenceLatent', 'ReferenceMultiLatent',
    'FluxKontextMultiReferenceLatentMethod', 'MOSSImageLayoutPrompt',
    'Krea2RegionsFromIdeogram', 'Krea2ApplyRegional',
    'ControlNetLoader', 'ControlNetApplyAdvanced', 'OpenposePreprocessor',
    'DWPreprocessor', 'UnetLoaderGGUF', 'FaceDetailer', 'SAMLoader',
    'UltralyticsDetectorProvider', 'GroundingDinoModelLoader (segment anything)',
    'smZ CLIPTextEncode', 'ImageResize+', 'ImageResizeKJv2',
    'MiniMaxH3ImageToVideo', 'EmptyMiniMaxH3LatentAV', 'MiniMaxH3SigmaShift',
    'MiniMaxH3AddGuide', 'VAEDecodeAudio', 'CreateVideo', 'SaveVideo',
}
process = subprocess.Popen(
    ['/entrypoint.sh'],
    env={**os.environ, 'COMFYUI_FORCE_CPU': '1', 'COMFYUI_SYNC_SERVER_ENABLED': '0',
         'COMFYUI_USE_SAGE_ATTENTION': '0', 'DOWNLOAD_MODELS': '', 'SECRET_RCLONE_CONFIG': ''},
)
try:
    deadline = time.monotonic() + 240
    while True:
        if process.poll() is not None:
            raise RuntimeError(f'ComfyUI exited with status {process.returncode}')
        try:
            with urlopen('http://127.0.0.1:8188/object_info', timeout=10) as response:
                nodes = json.load(response)
            break
        except (URLError, TimeoutError):
            if time.monotonic() >= deadline:
                raise RuntimeError('ComfyUI did not become ready within 240 seconds')
            time.sleep(2)
    missing = required - nodes.keys()
    if missing:
        raise RuntimeError(f'Missing required image nodes: {sorted(missing)}')
    clip_types = nodes['CLIPLoader']['input']['required']['type'][0]
    for family in ('stable_diffusion', 'flux2', 'krea2', 'moss_image', 'minimax'):
        if family not in clip_types:
            raise RuntimeError(f'Missing text encoder type: {family}')
    h3_inputs = nodes['MiniMaxH3ImageToVideo']['input']['optional']
    for frame in ('first_frame', 'last_frame'):
        if h3_inputs.get(frame, [None])[0] != 'IMAGE':
            raise RuntimeError(f'MiniMax H3 is missing its {frame} image input')
    custom_nodes = set(os.listdir('/ComfyUI/custom_nodes'))
    excluded = {'ComfyUI-WanVideoWrapper', 'ComfyUI-Wan-SVI2Pro-FLF',
                'ComfyUI-LTXVideo', 'ComfyUI-VideoHelperSuite'}
    if excluded & custom_nodes:
        raise RuntimeError(f'Unexpected video packages: {excluded & custom_nodes}')
    print(f'Smoke check passed: {len(required)} nodes, five encoder families, '
          f'{len(scripts)} Python scripts, rclone and FFmpeg.', flush=True)
finally:
    process.terminate()
    try:
        process.wait(timeout=15)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
