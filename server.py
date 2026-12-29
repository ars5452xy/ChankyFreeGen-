from fastapi import FastAPI, Query
from fastapi.responses import JSONResponse
import numpy as np
import hashlib
import random

app = FastAPI(title="FreeChunkGen API")


def hash_seed(seed: int, salt: int) -> np.random.Generator:
    raw = hashlib.sha256(f"{seed}:{salt}".encode()).digest()
    int_seed = int.from_bytes(raw[:8], "big")
    return np.random.default_rng(int_seed)


def fbm_2d(xs: np.ndarray, zs: np.ndarray, seed: int, freq: float, octaves: int = 4) -> np.ndarray:
    total = np.zeros_like(xs, dtype=np.float64)
    amp = 1.0
    norm = 0.0
    f = freq
    for i in range(octaves):
        phase_x = (seed * 1315423911 + i * 97531) % 10000
        phase_z = (seed * 2654435761 + i * 19381) % 10000
        v = (
            np.sin(xs * f + phase_x * 0.01) * np.cos(zs * f + phase_z * 0.01)
            + np.sin((xs + zs) * f * 0.7 + phase_x * 0.02) * 0.5
        ) / 1.5
        total += v * amp
        norm += amp
        amp *= 0.5
        f *= 2.03
    return total / norm


def fbm_3d(xs: np.ndarray, ys: np.ndarray, zs: np.ndarray, seed: int, freq: float) -> np.ndarray:
    p1 = (seed * 374761393) % 10000 * 0.01
    p2 = (seed * 668265263) % 10000 * 0.01
    v1 = np.sin(xs * freq + p1) * np.cos(ys * freq * 1.4 + p2) * np.sin(zs * freq - p1)
    v2 = np.cos((xs - zs) * freq * 1.7 + p2) * np.sin((ys + xs) * freq * 1.3 - p1)
    return (v1 + v2) * 0.5


def greedy_mesh_3d(grid: np.ndarray, base_y: int) -> list:
    # grid shape: (16, H, 16) -> [x, y, z]
    sx, sy, sz = grid.shape
    visited = np.zeros((sx, sy, sz), dtype=bool)
    regions = []

    for x in range(sx):
        for y in range(sy):
            for z in range(sz):
                blk = grid[x, y, z]
                if blk == "air" or visited[x, y, z]:
                    continue

                # Расширяем по Y
                y2 = y
                while y2 + 1 < sy and not visited[x, y2 + 1, z] and grid[x, y2 + 1, z] == blk:
                    y2 += 1

                # Расширяем по Z
                z2 = z
                while z2 + 1 < sz:
                    if np.all(~visited[x, y : y2 + 1, z2 + 1]) and np.all(grid[x, y : y2 + 1, z2 + 1] == blk):
                        z2 += 1
                    else:
                        break

                # Расширяем по X
                x2 = x
                while x2 + 1 < sx:
                    if np.all(~visited[x2 + 1, y : y2 + 1, z : z2 + 1]) and np.all(
                        grid[x2 + 1, y : y2 + 1, z : z2 + 1] == blk
                    ):
                        x2 += 1
                    else:
                        break

                visited[x : x2 + 1, y : y2 + 1, z : z2 + 1] = True
                regions.append([str(blk), int(x), int(y + base_y), int(z), int(x2), int(y2 + base_y), int(z2)])

    return regions


def generate_overworld(cx: int, cz: int, seed: int):
    H = 96
    grid = np.full((16, H, 16), "air", dtype=object)
    entities = []
    chests = []

    gx, gz = np.meshgrid(np.arange(16) + cx * 16, np.arange(16) + cz * 16, indexing="ij")
    cont = fbm_2d(gx, gz, seed, 0.006, 4)
    detail = fbm_2d(gx, gz, seed + 11, 0.04, 3)
    temp = fbm_2d(gx, gz, seed + 22, 0.004, 2)
    humid = fbm_2d(gx, gz, seed + 33, 0.005, 2)
    river = np.abs(fbm_2d(gx, gz, seed + 44, 0.008, 2))

    heights = np.clip(np.floor(46 + cont * 18 + detail * 4 - np.maximum(0, 0.12 - river) * 85), 28, 86).astype(int)
    water_level = 42

    xs, ys, zs = np.meshgrid(
        np.arange(16) + cx * 16, np.arange(H), np.arange(16) + cz * 16, indexing="ij"
    )
    c1 = np.abs(fbm_3d(xs, ys, zs, seed + 55, 0.045))
    c2 = np.abs(fbm_3d(xs, ys, zs, seed + 66, 0.052))
    cave_mask = (c1 < 0.12) & (c2 < 0.13) & (ys >= 5)

    rng = hash_seed(seed, cx * 73856093 ^ cz * 19349663)

    for x in range(16):
        for z in range(16):
            h = heights[x, z]
            t = temp[x, z]
            hu = humid[x, z]

            grid[x, 0, z] = "bedrock"
            grid[x, 1:18, z] = "deepslate"
            if h > 18:
                grid[x, 18 : h - 3, z] = "stone"

            # Поверхность по биому
            if t > 0.35 and hu < -0.1:
                # Меса
                bands = ["terracotta", "orange_terracotta", "red_terracotta", "yellow_terracotta", "white_terracotta"]
                for yy in range(max(18, h - 6), h + 1):
                    grid[x, yy, z] = bands[(yy + x) % len(bands)]
            elif t > 0.25 or h <= water_level:
                # Пустыня или пляж
                grid[x, max(1, h - 5) : max(1, h - 2), z] = "sandstone"
                grid[x, max(1, h - 2) : h + 1, z] = "sand"
            elif h >= 68:
                # Снежные пики
                grid[x, max(1, h - 3) : h, z] = "stone"
                grid[x, h, z] = "snow_block"
            elif t < -0.25:
                # Тайга
                grid[x, max(1, h - 3) : h, z] = "dirt"
                grid[x, h, z] = "podzol" if rng.random() < 0.45 else "grass_block"
            else:
                # Лес / Равнина
                grid[x, max(1, h - 3) : h, z] = "dirt"
                grid[x, h, z] = "grass_block"

            # Вода
            if h < water_level:
                grid[x, h + 1 : water_level + 1, z] = "water"

            # Вырезаем 3D-пещеры ниже слоя почвы
            for y in range(5, max(6, h - 4)):
                if cave_mask[x, y, z]:
                    grid[x, y, z] = "lava" if y <= 6 else "air"

            # Руды
            if h > 14 and rng.random() < 0.22:
                ry = int(rng.integers(5, h - 4))
                if grid[x, ry, z] in ("stone", "deepslate"):
                    prefix = "deepslate_" if grid[x, ry, z] == "deepslate" else ""
                    if ry <= 14 and rng.random() < 0.08:
                        ore = f"{prefix}diamond_ore"
                    elif ry <= 28 and rng.random() < 0.15:
                        ore = f"{prefix}gold_ore"
                    elif rng.random() < 0.35:
                        ore = f"{prefix}iron_ore"
                    else:
                        ore = f"{prefix}coal_ore"
                    grid[x, ry, z] = ore

    # Деревья и растительность
    for _ in range(int(rng.integers(1, 5))):
        tx = int(rng.integers(2, 13))
        tz = int(rng.integers(2, 13))
        th = heights[tx, tz]
        if th > water_level and grid[tx, th, tz] in ("grass_block", "podzol"):
            trunk_h = int(rng.integers(4, 6))
            log_type = "spruce_log" if temp[tx, tz] < -0.25 else ("birch_log" if rng.random() < 0.3 else "oak_log")
            leaf_type = "spruce_leaves" if "spruce" in log_type else ("birch_leaves" if "birch" in log_type else "oak_leaves")
            for ly in range(th + trunk_h - 1, th + trunk_h + 2):
                rad = 2 if ly < th + trunk_h + 1 else 1
                for lx in range(tx - rad, tx + rad + 1):
                    for lz in range(tz - rad, tz + rad + 1):
                        if 0 <= lx < 16 and 0 <= lz < 16 and ly < H:
                            if abs(lx - tx) + abs(lz - tz) < rad * 2:
                                grid[lx, ly, lz] = leaf_type
            grid[tx, th + 1 : th + trunk_h + 1, tz] = log_type

    # Спавн мирных мобов на поверхности
    if rng.random() < 0.45:
        mx, mz = int(rng.integers(3, 13)), int(rng.integers(3, 13))
        mh = heights[mx, mz]
        if mh > water_level and grid[mx, mh, mz] == "grass_block":
            mob = rng.choice(["cow", "pig", "sheep", "chicken"])
            entities.append([str(mob), mx, int(mh + 1), mz])

    return greedy_mesh_3d(grid, base_y=1), entities, chests


def generate_nether(cx: int, cz: int, seed: int):
    H = 80
    grid = np.full((16, H, 16), "netherrack", dtype=object)
    gx, gz = np.meshgrid(np.arange(16) + cx * 16, np.arange(16) + cz * 16, indexing="ij")
    xs, ys, zs = np.meshgrid(np.arange(16) + cx * 16, np.arange(H), np.arange(16) + cz * 16, indexing="ij")

    cavern = fbm_3d(xs, ys, zs, seed + 77, 0.04)
    grid[cavern > 0.05] = "air"
    grid[:, 0, :] = "bedrock"
    grid[:, H - 1, :] = "bedrock"

    # Озеро лавы до Y=22
    lava_mask = (ys <= 22) & (grid == "air")
    grid[lava_mask] = "lava"

    # Кварц и древние обломки
    rng = hash_seed(seed, cx * 9187 ^ cz * 3571)
    for _ in range(18):
        ox, oy, oz = int(rng.integers(0, 16)), int(rng.integers(5, H - 5)), int(rng.integers(0, 16))
        if grid[ox, oy, oz] == "netherrack":
            grid[ox, oy, oz] = "ancient_debris" if (oy <= 18 and rng.random() < 0.08) else "nether_quartz_ore"

    return greedy_mesh_3d(grid, base_y=1), [], []


def generate_end(cx: int, cz: int, seed: int):
    H = 72
    grid = np.full((16, H, 16), "air", dtype=object)
    gx, gz = np.meshgrid(np.arange(16) + cx * 16, np.arange(16) + cz * 16, indexing="ij")
    island = fbm_2d(gx, gz, seed + 99, 0.015, 3)

    for x in range(16):
        for z in range(16):
            if island[x, z] > 0.05:
                thickness = int((island[x, z] - 0.05) * 35) + 4
                top = 48 + int(island[x, z] * 10)
                grid[x, max(10, top - thickness) : top + 1, z] = "end_stone"

    return greedy_mesh_3d(grid, base_y=1), [], []


@app.get("/chunk")
def get_chunk(
    cx: int = Query(...),
    cz: int = Query(...),
    seed: int = Query(12345),
    dim: str = Query("overworld"),
):
    if dim == "nether":
        regions, entities, chests = generate_nether(cx, cz, seed)
    elif dim == "end":
        regions, entities, chests = generate_end(cx, cz, seed)
    else:
        regions, entities, chests = generate_overworld(cx, cz, seed)

    return JSONResponse(
        {
            "ok": True,
            "cx": cx,
            "cz": cz,
            "seed": seed,
            "dim": dim,
            "regions": regions,
            "entities": entities,
            "chests": chests,
        }
    )


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
