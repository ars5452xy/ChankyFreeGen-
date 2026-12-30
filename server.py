from fastapi import FastAPI, Query
from fastapi.responses import Response
import numpy as np
import requests
import subprocess
import threading
import struct
import shutil
import json
import time
import os

app = FastAPI(title="VanillaChunkAPI")

MC_DIR = "/app/mc"
BRIDGE_HOST = "127.0.0.1"
BRIDGE_PORT = 8081

AIR_BLOCKS = {"air", "cave_air", "void_air", "structure_void", "light"}

NORMALIZE_MAP = {
    "grass": "short_grass",
    "wall_torch": "torch",
    "soul_wall_torch": "soul_torch",
    "redstone_wall_torch": "redstone_torch",
    "bubble_column": "water",
    "kelp_plant": "kelp",
    "tall_seagrass": "seagrass",
    "cave_vines_plant": "cave_vines",
    "weeping_vines_plant": "weeping_vines",
    "twisting_vines_plant": "twisting_vines",
    "chorus_plant": "purpur_block",
    "infested_stone": "stone",
    "infested_deepslate": "deepslate",
    "infested_cobblestone": "cobblestone",
    "infested_stone_bricks": "stone_bricks",
    "infested_mossy_stone_bricks": "mossy_stone_bricks",
    "infested_cracked_stone_bricks": "cracked_stone_bricks",
    "infested_chiseled_stone_bricks": "chiseled_stone_bricks",
    "chain": "iron_chain",
    "water_cauldron": "cauldron",
    "lava_cauldron": "cauldron",
    "powder_snow_cauldron": "cauldron",
    "potted_fern": "fern",
    "potted_dandelion": "dandelion",
    "potted_poppy": "poppy",
    "bamboo_sapling": "bamboo",
}

mc_proc = None
is_booting = False
boot_error = None
boot_log_lines = []

chunk_cache = {}
chunk_jobs = {}
chunk_errors = {}
lock = threading.Lock()


def parse_mc_seed(raw_seed: str) -> int:
    s = (raw_seed or "").strip()
    if not s or s == "0":
        return 12345
    try:
        return int(s)
    except ValueError:
        h = 0
        for ch in s:
            h = (31 * h + ord(ch)) & 0xFFFFFFFF
        if h >= 0x80000000:
            h -= 0x100000000
        return h


def compact_json(obj) -> Response:
    raw = json.dumps(obj, separators=(",", ":"), ensure_ascii=False)
    return Response(content=raw, media_type="application/json")


def send_mc_cmd(cmd: str):
    if mc_proc is not None and mc_proc.poll() is None and mc_proc.stdin is not None:
        mc_proc.stdin.write(cmd + "\n")
        mc_proc.stdin.flush()


def prepare_mc_files():
    os.makedirs(MC_DIR, exist_ok=True)
    with open(os.path.join(MC_DIR, "eula.txt"), "w", encoding="utf-8") as f:
        f.write("eula=true\n")

    props = (
        "server-port=25565\n"
        "level-name=world\n"
        "level-seed=12345\n"
        "spawn-chunk-size=0\n"
        "view-distance=2\n"
        "simulation-distance=2\n"
        "max-players=1\n"
        "online-mode=false\n"
        "spawn-protection=0\n"
        "allow-nether=false\n"
        "max-tick-time=-1\n"
        "pause-when-empty-seconds=-1\n"
    )
    with open(os.path.join(MC_DIR, "server.properties"), "w", encoding="utf-8") as f:
        f.write(props)

    with open(os.path.join(MC_DIR, "bukkit.yml"), "w", encoding="utf-8") as f:
        f.write("settings:\n  allow-end: false\n")


def stop_mc():
    global mc_proc
    if mc_proc is not None and mc_proc.poll() is None:
        try:
            send_mc_cmd("stop")
            mc_proc.wait(timeout=15)
        except Exception:
            mc_proc.kill()
    mc_proc = None


def drain_stdout(proc):
    global boot_log_lines
    try:
        while proc.poll() is None and proc.stdout is not None:
            line = proc.stdout.readline()
            if line:
                clean = line.strip()
                boot_log_lines.append(clean)
                if len(boot_log_lines) > 60:
                    boot_log_lines.pop(0)
            else:
                time.sleep(0.1)
    except Exception:
        pass


def boot_mc_background():
    global mc_proc, is_booting, boot_error, boot_log_lines
    try:
        stop_mc()
        boot_log_lines = []
        if os.path.exists(MC_DIR):
            for entry in os.listdir(MC_DIR):
                if entry.startswith("fcg_") or entry in ("world", "world_nether", "world_the_end"):
                    shutil.rmtree(os.path.join(MC_DIR, entry), ignore_errors=True)

        prepare_mc_files()

        mc_proc = subprocess.Popen(
            [
                "java",
                "-Xms900M",
                "-Xmx1450M",
                "-XX:+UseG1GC",
                "-XX:MaxGCPauseMillis=50",
                "-jar",
                "paper.jar",
                "nogui",
            ],
            cwd=MC_DIR,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )

        start_ts = time.time()
        while time.time() - start_ts < 150:
            if mc_proc.poll() is not None:
                tail = " | ".join(boot_log_lines[-5:])
                boot_error = f"Java exit {mc_proc.returncode}: {tail}"
                return

            line = mc_proc.stdout.readline()
            if line:
                clean = line.strip()
                boot_log_lines.append(clean)
                if len(boot_log_lines) > 60:
                    boot_log_lines.pop(0)
                if "Done (" in clean and "For help" in clean:
                    boot_error = None
                    threading.Thread(target=drain_stdout, args=(mc_proc,), daemon=True).start()
                    return
            else:
                time.sleep(0.1)

        boot_error = "Timeout waiting for Done(): " + " | ".join(boot_log_lines[-4:])
    except Exception as e:
        boot_error = str(e)
    finally:
        is_booting = False


@app.on_event("startup")
def on_startup():
    global is_booting
    with lock:
        if not is_booting and (mc_proc is None or mc_proc.poll() is not None):
            is_booting = True
            threading.Thread(target=boot_mc_background, daemon=True).start()
def greedy_mesh_3d_fast(grid: np.ndarray, raw_palette: list):
    sx, sy, sz = grid.shape
    non_air_y = np.where(np.any(grid != 0, axis=(0, 2)))[0]
    if len(non_air_y) == 0:
        return [], []
    y_min = int(non_air_y[0])
    y_max = int(non_air_y[-1]) + 1

    visited = np.zeros((sx, y_max, sz), dtype=bool)
    out_palette = []
    out_pal_idx = {}
    regions = []

    for x in range(sx):
        for y in range(y_min, y_max):
            for z in range(sz):
                pid = int(grid[x, y, z])
                if pid == 0 or visited[x, y, z]:
                    continue

                y2 = y
                while y2 + 1 < y_max and not visited[x, y2 + 1, z] and grid[x, y2 + 1, z] == pid:
                    y2 += 1

                z2 = z
                while z2 + 1 < sz:
                    if not np.any(visited[x, y : y2 + 1, z2 + 1]) and np.all(grid[x, y : y2 + 1, z2 + 1] == pid):
                        z2 += 1
                    else:
                        break

                x2 = x
                while x2 + 1 < sx:
                    if not np.any(visited[x2 + 1, y : y2 + 1, z : z2 + 1]) and np.all(
                        grid[x2 + 1, y : y2 + 1, z : z2 + 1] == pid
                    ):
                        x2 += 1
                    else:
                        break

                visited[x : x2 + 1, y : y2 + 1, z : z2 + 1] = True
                bname = raw_palette[pid]
                if bname not in out_pal_idx:
                    out_pal_idx[bname] = len(out_palette)
                    out_palette.append(bname)
                regions.append([out_pal_idx[bname], int(x), int(y + 1), int(z), int(x2), int(y2 + 1), int(z2)])

    return out_palette, regions


def split_into_pages(palette: list, regions: list, max_chars: int = 18500) -> list:
    pal_overhead = len(json.dumps(palette, separators=(",", ":"))) + 120
    if not regions:
        return [[]]
    pages = []
    cur = []
    cur_len = pal_overhead
    for r in regions:
        r_len = len(json.dumps(r, separators=(",", ":"))) + 1
        if cur and cur_len + r_len > max_chars:
            pages.append(cur)
            cur = [r]
            cur_len = pal_overhead + r_len
        else:
            cur.append(r)
            cur_len += r_len
    if cur:
        pages.append(cur)
    return pages


def fetch_vanilla_chunk(cx: int, cz: int, seed: int, dim: str):
    y_height = 320 if dim == "overworld" else (256 if dim == "end" else 128)
    target = "http://" + BRIDGE_HOST + ":" + str(BRIDGE_PORT) + "/rawbin"
    try:
        resp = requests.get(target, params={"cx": cx, "cz": cz, "seed": seed, "dim": dim}, timeout=90)
        resp.raise_for_status()
    except Exception as ex:
        plug_logs = [l for l in boot_log_lines if "ChunkBridge" in l or "ERROR" in l or "Exception" in l or "failed" in l]
        raise RuntimeError(f"Bridge err: {ex} | logs: {' || '.join(plug_logs[-5:])}")

    buf = resp.content
    if buf.startswith(b"ERR:"):
        raise RuntimeError(buf.decode("utf-8", errors="replace"))

    offset = 0
    pal_count = struct.unpack_from(">H", buf, offset)[0]
    offset += 2
    raw_palette = []
    for _ in range(pal_count):
        slen = struct.unpack_from(">H", buf, offset)[0]
        offset += 2
        full_str = buf[offset : offset + slen].decode("utf-8")
        offset += slen
        if "[" in full_str:
            bname, state_part = full_str.split("[", 1)
            bname = NORMALIZE_MAP.get(bname, bname)
            clean_props = [p for p in state_part[:-1].split(",") if not p.startswith("waterlogged=")]
            if clean_props:
                full_str = f"{bname}[{','.join(clean_props)}]"
            else:
                full_str = bname
        else:
            full_str = NORMALIZE_MAP.get(full_str, full_str)

        base_only = full_str.split("[", 1)[0]
        if base_only in AIR_BLOCKS:
            raw_palette.append("air")
        else:
            raw_palette.append(full_str)

    expected = 16 * y_height * 16
    voxels = np.frombuffer(buf, dtype=">u2", count=expected, offset=offset).copy()
    for idx, bname in enumerate(raw_palette):
        if bname == "air" and idx != 0:
            voxels[voxels == idx] = 0

    grid = voxels.reshape((16, y_height, 16))
    palette, regions = greedy_mesh_3d_fast(grid, raw_palette)
    pages = split_into_pages(palette, regions, max_chars=18500)
    return palette, pages


def prefetch_neighbors(cx: int, cz: int, seed: int, dim: str):
    for dx, dz in ((1, 0), (0, 1)):
        nkey = (cx + dx, cz + dz, seed, dim)
        if nkey not in chunk_cache and nkey not in chunk_jobs and len(chunk_cache) < 250:
            chunk_jobs[nkey] = True
            threading.Thread(target=build_chunk_worker, args=(nkey, False), daemon=True).start()


def build_chunk_worker(key, do_prefetch: bool = True):
    cx, cz, seed, dim = key
    try:
        palette, pages = fetch_vanilla_chunk(cx, cz, seed, dim)
        chunk_cache[key] = (palette, pages)
        if do_prefetch:
            prefetch_neighbors(cx, cz, seed, dim)
    except Exception as e:
        chunk_errors[key] = str(e)
    finally:
        chunk_jobs.pop(key, None)


@app.get("/")
def health():
    return {
        "status": "ok",
        "booting": is_booting,
        "error": boot_error,
        "cached_chunks": len(chunk_cache),
        "log": boot_log_lines[-20:],
    }


@app.get("/chunk")
def get_chunk(
    cx: int = Query(...),
    cz: int = Query(...),
    seed: str = Query("12345"),
    dim: str = Query("overworld"),
    page: int = Query(0),
):
    global is_booting, boot_error
    num_seed = parse_mc_seed(seed)
    with lock:
        ready = (mc_proc is not None and mc_proc.poll() is None and not is_booting)
        if not ready:
            if boot_error and not is_booting:
                err_msg = boot_error
                boot_error = None
                return compact_json({"ready": -1, "status": "error", "error": err_msg})
            if not is_booting:
                is_booting = True
                threading.Thread(target=boot_mc_background, daemon=True).start()
            return compact_json({"ready": 0, "status": "warming_up"})

        key = (cx, cz, num_seed, dim)
        if key in chunk_cache:
            palette, pages = chunk_cache[key]
            total = len(pages)
            idx = max(0, min(page, total - 1))
            if page == 0:
                prefetch_neighbors(cx, cz, num_seed, dim)
            return compact_json({
                "ready": 1,
                "cx": cx,
                "cz": cz,
                "page": idx,
                "pages": total,
                "palette": palette,
                "regions": pages[idx],
            })

        if key in chunk_errors:
            err = chunk_errors.pop(key)
            return compact_json({"ready": -1, "status": "error", "error": err})

        if key not in chunk_jobs:
            chunk_jobs[key] = True
            threading.Thread(target=build_chunk_worker, args=(key, True), daemon=True).start()

        return compact_json({"ready": 0, "status": "generating_chunk"})
