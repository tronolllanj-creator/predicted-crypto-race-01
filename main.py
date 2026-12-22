import os
import sys
import shutil
import json
from pathlib import Path

def main() -> int:
    # Resolve PREDICTED.json location: beside this script or /bot/PREDICTED.json
    script_dir = Path(__file__).resolve().parent
    candidates = [
        script_dir / "PREDICTED.json",
        Path("/bot/PREDICTED.json"),
    ]
    src = None
    for c in candidates:
        if c.is_file():
            src = c
            break
    if src is None:
        print("ERROR: PREDICTED.json not found beside script or at /bot/PREDICTED.json", file=sys.stderr)
        return 1
    
    # Determine output directory
    out_dir = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    dst = out_dir / "PREDICTED.json"
    
    # Copy byte-identical
    shutil.copy2(src, dst)
    
    # Verify byte-identical
    src_bytes = src.read_bytes()
    dst_bytes = dst.read_bytes()
    if src_bytes != dst_bytes:
        print("ERROR: copy verification failed (bytes differ)", file=sys.stderr)
        return 1
    
    # Print one summary line
    size = len(src_bytes)
    print(f"copied PREDICTED.json ({size} bytes) -> {dst}")
    return 0

if __name__ == "__main__":
    sys.exit(main())
