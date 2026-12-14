"""Regenerate src/sims4mcp/protos from Llama Logic's .proto files.

Usage: python scripts/gen_protos.py <path to LlamaLogic/LlamaLogic.Protobuf/Protos>
Needs grpcio-tools (dev only). The generated modules import each other as a package.
"""

import re
import sys
from pathlib import Path

from grpc_tools import protoc

src = Path(sys.argv[1]).resolve()
out = Path(__file__).resolve().parent.parent / "src" / "sims4mcp" / "protos"
protos = sorted(p.name for p in src.glob("*.proto"))
code = protoc.main(["protoc", f"-I{src}", f"--python_out={out}", *protos])
if code:
    sys.exit(code)
for f in out.glob("*_pb2.py"):
    text = f.read_text(encoding="utf-8")
    fixed = re.sub(r"^import (\w+_pb2) as ", r"from . import \1 as ", text, flags=re.M)
    f.write_text(fixed, encoding="utf-8")
print(f"generated {len(protos)} modules in {out}")
