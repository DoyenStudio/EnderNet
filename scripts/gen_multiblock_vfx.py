# coding=utf-8
"""生成纳米蜂群与奇点黑洞所需的网易自由模型几何、骨架并写入 netease_models.json。

    python -B scripts/gen_multiblock_vfx.py          # 生成
    python -B scripts/gen_multiblock_vfx.py --check  # 门禁检查

`netease_models.json` 为共用文件，仅维护本脚本拥有的两个条目，保留 `endernet_network_overlay` 等其余条目。
"""

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHARED_MODELS = "models/netease_models.json"
SWARM_PARTICLE_COUNT = 84


def _build_swarm_mesh():
    poses = []
    uvcoords = []
    vertices = []
    indices = []
    corners = ((-0.5, -0.5), (0.5, -0.5), (0.5, 0.5), (-0.5, 0.5))
    uvs = ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))
    for pid in range(SWARM_PARTICLE_COUNT):
        base = pid * 4
        # 将粒子编号编码到 [-0.8, 0.8] 内，避免超出自由模型局部包围盒被引擎裁切或量化
        z_code = (float(pid) / float(SWARM_PARTICLE_COUNT)) * 1.6 - 0.8
        for corner_i in range(4):
            cx, cy = corners[corner_i]
            u, v = uvs[corner_i]
            poses.extend([cx, cy, z_code])
            uvcoords.extend([u, v])
            vidx = base + corner_i
            vertices.extend([vidx, 0, vidx, 0])
        indices.extend([base, base + 1, base + 2, base, base + 2, base + 3])
    return {
        "version": "0.1.0",
        "mesh": [{
            "material": "textures/endernet/visualizer/white",
            "fields": ["pos", "normal", "uvcoord", "weight"],
            "indices": indices,
            "vertices": vertices,
            "poses": poses,
            "normals": [0, 0, 1],
            "uvcoords": uvcoords,
            "weights": ["root", 1.0],
        }],
    }


def _build_cube_mesh():
    # 单位立方体 [-1, 1]^3，6 个面共 24 顶点 / 12 三角形，供 3D 射线步进黑洞着色器使用
    faces = [
        # +Z
        ((-1, -1, 1), (1, -1, 1), (1, 1, 1), (-1, 1, 1), (0, 0, 1)),
        # -Z
        ((1, -1, -1), (-1, -1, -1), (-1, 1, -1), (1, 1, -1), (0, 0, -1)),
        # +X
        ((1, -1, 1), (1, -1, -1), (1, 1, -1), (1, 1, 1), (1, 0, 0)),
        # -X
        ((-1, -1, -1), (-1, -1, 1), (-1, 1, 1), (-1, 1, -1), (-1, 0, 0)),
        # +Y
        ((-1, 1, 1), (1, 1, 1), (1, 1, -1), (-1, 1, -1), (0, 1, 0)),
        # -Y
        ((-1, -1, -1), (1, -1, -1), (1, -1, 1), (-1, -1, 1), (0, -1, 0)),
    ]
    poses = []
    normals = []
    uvcoords = []
    vertices = []
    indices = []
    uvs = ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))
    for fidx, (p0, p1, p2, p3, nrm) in enumerate(faces):
        normals.extend([float(nrm[0]), float(nrm[1]), float(nrm[2])])
        base = fidx * 4
        for ci, p in enumerate((p0, p1, p2, p3)):
            poses.extend([float(p[0]), float(p[1]), float(p[2])])
            uvcoords.extend([uvs[ci][0], uvs[ci][1]])
            vidx = base + ci
            vertices.extend([vidx, fidx, vidx, 0])
        indices.extend([base, base + 1, base + 2, base, base + 2, base + 3])
    return {
        "version": "0.1.0",
        "mesh": [{
            "material": "textures/endernet/visualizer/white",
            "fields": ["pos", "normal", "uvcoord", "weight"],
            "indices": indices,
            "vertices": vertices,
            "poses": poses,
            "normals": normals,
            "uvcoords": uvcoords,
            "weights": ["root", 1.0],
        }],
    }


def _build_skeleton(half_extent):
    identity = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0]]
    bounds = [[-half_extent, -half_extent, -half_extent], [half_extent, half_extent, half_extent]]
    return {
        "skeleton": [{
            "name": "root",
            "parent": "root",
            "initpos": [0, 0, 0],
            "initquaternion": [0, 0, 0, 1],
            "initscale": [1, 1, 1],
            "offmtx": identity,
            "boundingbox": bounds,
        }],
        "boundingbox": bounds,
    }


def assets():
    models = {
        "endernet_nanite_swarm": {
            "mesh": "mesh/endernet_nanite_swarm.json",
            "skeleton": "skeleton/endernet_nanite_swarm.json",
            "material": "endernet_nanite_swarm",
            "dy_load": True,
        },
        "endernet_singularity_bh": {
            "mesh": "mesh/endernet_singularity_bh.json",
            "skeleton": "skeleton/endernet_singularity_bh.json",
            "material": "endernet_singularity_bh",
            "dy_load": True,
        },
    }
    out = {}
    for rel, data in (
        ("models/mesh/endernet_nanite_swarm.json", _build_swarm_mesh()),
        ("models/skeleton/endernet_nanite_swarm.json", _build_skeleton(4.0)),
        ("models/mesh/endernet_singularity_bh.json", _build_cube_mesh()),
        ("models/skeleton/endernet_singularity_bh.json", _build_skeleton(4.0)),
        (SHARED_MODELS, models),
    ):
        out[rel] = (json.dumps(data, indent=2) + "\n").encode("utf-8")
    return out


def merged_models(path, content):
    existing = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    existing.update(json.loads(content.decode("utf-8")))
    return (json.dumps(existing, indent=2) + "\n").encode("utf-8")


def same_text(path, content):
    return path.is_file() and path.read_bytes().replace(b"\r\n", b"\n") == content


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    changed = []
    for rel, content in assets().items():
        path = ROOT / "endernet_rp" / rel
        if rel == SHARED_MODELS:
            content = merged_models(path, content)
        if same_text(path, content):
            continue
        changed.append(rel)
        if not args.check:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
    print("Multiblock VFX assets: %d %s" % (len(changed), "stale" if args.check else "updated"))
    for rel in changed:
        print("  " + rel)
    return 1 if args.check and changed else 0


if __name__ == "__main__":
    raise SystemExit(main())
