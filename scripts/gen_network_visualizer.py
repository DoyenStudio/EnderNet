# coding=utf-8
"""生成网络查看器的刚体四边形模型、白色贴图与 16 像素工具图标。

    python -B scripts/gen_network_visualizer.py [--check] [--force]

图标是手绘的，作者可能改过：默认只在缺失时生成，`--force` 才覆盖，`--check` 只查它在不在、
是不是 16 × 16。JSON 按内容比（不管行尾）；`netease_models.json` 是共用文件，只维护本工具那一个键。
"""
import argparse
import json
from pathlib import Path

from _png import png_bytes

ROOT = Path(__file__).resolve().parent.parent


def assets():
    identity = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0]]
    bounds = [[-0.5, -0.5, -0.01], [0.5, 0.5, 0.01]]
    mesh = {"version": "0.1.0", "mesh": [{
        "material": "textures/endernet/visualizer/white",
        "fields": ["pos", "normal", "uvcoord", "weight"],
        "indices": [0, 1, 2, 0, 2, 3],
        "vertices": [0, 0, 0, 0, 1, 0, 1, 0, 2, 0, 2, 0, 3, 0, 3, 0],
        "poses": [-0.5, -0.5, 0, 0.5, -0.5, 0, 0.5, 0.5, 0, -0.5, 0.5, 0],
        "normals": [0, 0, 1], "uvcoords": [0, 0, 1, 0, 1, 1, 0, 1],
        "weights": ["root", 1.0],
    }]}
    skeleton = {"skeleton": [{
        "name": "root", "parent": "root", "initpos": [0, 0, 0],
        "initquaternion": [0, 0, 0, 1], "initscale": [1, 1, 1],
        "offmtx": identity, "boundingbox": bounds,
    }], "boundingbox": bounds}
    models = {"endernet_network_overlay": {
        "mesh": "mesh/endernet_network_overlay.json",
        "skeleton": "skeleton/endernet_network_overlay.json",
        "material": "endernet_network_overlay", "dy_load": True,
    }}
    out = {}
    for path, data in (("models/mesh/endernet_network_overlay.json", mesh),
                       ("models/skeleton/endernet_network_overlay.json", skeleton),
                       ("models/netease_models.json", models)):
        out[path] = (json.dumps(data, indent=2) + "\n").encode("utf-8")
    palette = {".": (0, 0, 0, 0), "k": (36, 48, 63, 255),
               "g": (77, 96, 112, 255), "s": (173, 194, 205, 255),
               "w": (234, 244, 246, 255), "b": (22, 61, 85, 255),
               "c": (87, 198, 255, 255), "n": (83, 232, 135, 255)}
    rows = ["................", "....kkkkkkkk....", "...kwwwwwwwsk...",
            "...kwbbbbbbsk...", "...kwbnccnbsk...", "...kwbbbcbbsk...",
            "...kwbnccnbsk...", "...kwbbbcbbsk...", "...kwbbbnbbsk...",
            "...kwwssssssk...", "....kgcggngk....", ".....ksssgk.....",
            "......kggk......", "......ksgk......", "......kkkk......",
            "................"]
    out["textures/endernet/items/network_visualizer.png"] = png_bytes(
        [[palette[p] for p in row] for row in rows])
    out["textures/endernet/visualizer/white.png"] = png_bytes([[(255, 255, 255, 255)]])
    return out


ICON = "textures/endernet/items/network_visualizer.png"
SHARED_MODELS = "models/netease_models.json"


def png_size(data):
    """PNG 的宽高（IHDR 里）；不是 PNG 返回 None。"""
    if data[:8] != b"\x89PNG\r\n\x1a\n" or len(data) < 24:
        return None
    return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")


def merged_models(path, content):
    """共用的 `netease_models.json`：只改本工具的键，别的条目原样保留。"""
    existing = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    existing.update(json.loads(content.decode("utf-8")))
    return (json.dumps(existing, indent=2) + "\n").encode("utf-8")


def same_text(path, content):
    return path.is_file() and path.read_bytes().replace(b"\r\n", b"\n") == content


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--force", action="store_true", help="连手绘图标一起覆盖")
    args = parser.parse_args()
    changed = []
    for relative, content in assets().items():
        path = ROOT / "endernet_rp" / relative
        if relative == ICON and not args.force:
            if path.is_file() and png_size(path.read_bytes()) == (16, 16):
                continue
        elif relative == SHARED_MODELS:
            content = merged_models(path, content)
            if same_text(path, content):
                continue
        elif relative.endswith(".json"):
            if same_text(path, content):
                continue
        elif path.is_file() and path.read_bytes() == content:
            continue
        changed.append(relative)
        if not args.check:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
    print("Viewer assets: %d %s" % (len(changed), "stale" if args.check else "updated"))
    for relative in changed:
        print("  " + relative)
    return 1 if args.check and changed else 0


if __name__ == "__main__":
    raise SystemExit(main())
