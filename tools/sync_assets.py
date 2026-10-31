"""Bundle the firmware schema and Homey presets, and regenerate Python protobufs."""

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--check", action="store_true")
parser.add_argument("--firmware", type=Path)
parser.add_argument("--homey", type=Path)
args = parser.parse_args()
root = Path(__file__).resolve().parents[1]
firmware = args.firmware or root.parent / "luxio-firmware"
homey = args.homey or root.parent / "luxio-homey"
target = root / "custom_components" / "luxio"
schema = (firmware / "shared/protocol/luxio.proto").read_bytes()
source = (homey / "drivers/luxio/presets.ts").read_text()
presets = json.loads(
    source.split("export const presets: Preset[] = ", 1)[1].strip().removesuffix(";")
)

with tempfile.TemporaryDirectory() as temporary:
    directory = Path(temporary)
    (directory / "luxio.proto").write_bytes(schema)
    subprocess.run(
        [
            sys.executable,
            "-m",
            "grpc_tools.protoc",
            f"-I{directory}",
            f"--python_out={directory}",
            str(directory / "luxio.proto"),
        ],
        check=True,
    )
    assets = {
        "luxio.proto": schema,
        "luxio_pb2.py": (directory / "luxio_pb2.py").read_bytes(),
        "presets.json": (json.dumps(presets, indent=2) + "\n").encode(),
    }
    for name, content in assets.items():
        if args.check:
            if not (target / name).exists() or (target / name).read_bytes() != content:
                sys.exit(f"Out of date: {name}; run tools/sync_assets.py")
        else:
            (target / name).write_bytes(content)
print(f"{'Checked' if args.check else 'Updated'} protocol and {len(presets)} presets")
