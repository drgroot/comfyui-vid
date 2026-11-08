"""Fetch pinned source and aggregate requirements for one dependency resolution."""

from pathlib import Path
import subprocess
import sys

if sys.argv[1:] == ["--wheel-requirements"]:
    from packaging.utils import parse_wheel_filename

    requirements = []
    for wheel in sorted(Path("/wheels").glob("*.whl")):
        name, version, _, _ = parse_wheel_filename(wheel.name)
        requirements.append(f"{name}=={version}")
    Path("/wheels/requirements.txt").write_text("\n".join(requirements) + "\n")
    raise SystemExit(0)

BUILD = Path(__file__).resolve().parent
COMFYUI = Path('/ComfyUI')
requirements = [f'-r {BUILD / "requirements-image.txt"}']
for line in (BUILD / 'nodes.lock').read_text().splitlines():
    if not line.strip() or line.startswith('#'):
        continue
    name, url, commit = line.split()
    destination = COMFYUI if name == 'ComfyUI' else COMFYUI / 'custom_nodes' / name
    destination.mkdir(parents=True, exist_ok=True)
    subprocess.run(['git', 'init', '--quiet', str(destination)], check=True)
    subprocess.run(['git', '-C', str(destination), 'fetch', '--depth', '1', url, commit], check=True)
    subprocess.run(['git', '-C', str(destination), 'checkout', '--quiet', 'FETCH_HEAD'], check=True)
    package_requirements = destination / 'requirements.txt'
    if package_requirements.exists():
        requirements.append(f'-r {package_requirements}')

(BUILD / 'requirements-all.txt').write_text('\n'.join(requirements) + '\n')
