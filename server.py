from fastapi import FastAPI, Query
from fastapi.responses import JSONResponse
import anvil
import numpy as np
import subprocess
import threading
import traceback
import shutil
import time
import os

app = FastAPI(title="VanillaChunkAPI")

MC_DIR = "/app/mc"

mc_proc = None
current_seed = None
is_booting = False
boot_error = None
boot_log_lines = []

chunk_cache = {}
chunk_jobs = {}
chunk_errors = {}
lock = threading.Lock()

def send_mc_cmd(cmd: str):
    if mc_proc is not None and mc_proc.poll() is None and mc_proc.stdin is not None:
        mc_proc.stdin.write(cmd + "\n")
        mc_proc.stdin.flush()

def prepare_mc_files(seed: int):
    os.makedirs(MC_DIR, exist_ok=True)
    jar_path = os.path.join(MC_DIR, "paper.jar")
    if not os.path.exists(jar_path):
        raise RuntimeError("paper.jar missing in /app/mc")

    with open(os.path.join(MC_DIR, "eula.txt"), "w", encoding="utf-8") as f:
        f.write("eula=true\n")

    props = (
        "server-port=25565\n"
        f"level-seed={seed}\n"
        "view-distance=2\n"
        "simulation-distance=2\n"
        "max-players=1\n"
        "online-mode=false\n"
        "spawn-protection=0\n"
        "allow-nether=true\n"
        "pause-when-empty-seconds=-1\n"
    )
    with open(os.path.join(MC_DIR, "server.properties"), "w", encoding="utf-8") as f:
        f.write(props)

    with open(os.path.join(MC_DIR, "bukkit.yml"), "w", encoding="utf-8") as f:
        f.write("settings:\n  allow-end: true\n")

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
                if len(boot_log_lines) > 40:
                    boot_log_lines.pop(0)
            else:
                time.sleep(0.1)
    except Exception:
        pass

def boot_mc_background(seed: int):
    global mc_proc, current_seed, is_booting, boot_error, boot_log_lines, chunk_cache, chunk_jobs, chunk_errors
    try:
        stop_mc()
        boot_log_lines = []
        chunk_cache.clear()
        chunk_jobs.clear()
        chunk_errors.clear()

        if current_seed != seed:
            for folder in ("world", "world_nether", "world_the_end"):
                p = os.path.join(MC_DIR, folder)
                if os.path.exists(p):
                    shutil.rmtree(p, ignore_errors=True)
            current_seed = seed

        prepare_mc_files(seed)

        mc_proc = subprocess.Popen(
            [
                "java",
                "-Xms900M",
                "-Xmx1400M",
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
        while time.time() - start_ts < 120:
            if mc_proc.poll() is not None:
                tail = " | ".join(boot_log_lines[-5:])
                boot_error = f"Java exit {mc_proc.returncode}: {tail}"
                return

            line = mc_proc.stdout.readline()
            if line:
                clean = line.strip()
                boot_log_lines.append(clean)
                if len(boot_log_lines) > 40:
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

def greedy_mesh_3d(grid: np.ndarray) -> list:
    sx, sy, sz = grid.shape
    visited = np.zeros((sx, sy, sz), dtype=bool)
    regions = []

    for x in range(sx):
        for y in range(sy):
            for z in range(sz):
                blk = grid[x, y, z]
                if blk in ("air", "cave_air", "void_air") or visited[x, y, z]:
                    continue

                y2 = y
                while y2 + 1 < sy and not visited[x, y2 + 1, z] and grid[x, y2 + 1, z] == blk:
                    y2 += 1

                z2 = z
                while z2 + 1 < sz:
                    if np.all(~visited[x, y : y2 + 1, z2 + 1]) and np.all(grid[x, y : y2 + 1, z2 + 1] == blk):
                        z2 += 1
                    else:
                        break

                x2 = x
                while x2 + 1 < sx:
                    if np.all(~visited[x2 + 1, y : y2 + 1, z : z2 + 1]) and np.all(
                        grid[x2 + 1, y : y2 + 1, z : z2 + 1] == blk
                    ):
                        x2 += 1
                    else:
                        break

                visited[x : x2 + 1, y : y2 + 1, z : z2 + 1] = True
                regions.append([str(blk), int(x), int(y + 1), int(z), int(x2), int(y2 + 1), int(z2)])

    return regions

def find_mca_file(dim: str, rx: int, rz: int) -> str:
    target_name = f"r.{rx}.{rz}.mca"
    candidates = [
        os.path.join(MC_DIR, "world", "region", target_name),
        os.path.join(MC_DIR, "world", "dimensions", "minecraft", "overworld", "region", target_name),
    ]
    if dim == "nether":
        candidates = [
            os.path.join(MC_DIR, "world_nether", "DIM-1", "region", target_name),
            os.path.join(MC_DIR, "world", "DIM-1", "region", target_name),
            os.path.join(MC_DIR, "world", "dimensions", "minecraft", "the_nether", "region", target_name),
        ]
    elif dim == "end":
        candidates = [
            os.path.join(MC_DIR, "world_the_end", "DIM1", "region", target_name),
            os.path.join(MC_DIR, "world", "DIM1", "region", target_name),
            os.path.join(MC_DIR, "world", "dimensions", "minecraft", "the_end", "region", target_name),
        ]

    for c in candidates:
        if os.path.exists(c):
            return c

    for root, _, files in os.walk(MC_DIR):
        if target_name in files:
            if dim == "nether" and ("nether" in root or "DIM-1" in root):
                return os.path.join(root, target_name)
            if dim == "end" and ("end" in root or "DIM1" in root):
                return os.path.join(root, target_name)
            if dim == "overworld" and "DIM" not in root and "nether" not in root and "end" not in root:
                return os.path.join(root, target_name)
    return ""

def fetch_vanilla_chunk(cx: int, cz: int, seed: int, dim: str):
    dim_cmd = "minecraft:overworld"
    y_start = -64
    y_height = 192

    if dim == "nether":
        dim_cmd = "minecraft:the_nether"
        y_start = 0
        y_height = 128
    elif dim == "end":
        dim_cmd = "minecraft:the_end"
        y_start = 0
        y_height = 128

    wx = cx * 16 + 8
    wz = cz * 16 + 8

    send_mc_cmd(f"execute in {dim_cmd} if block {wx} 64 {wz} air")
    time.sleep(0.4)
    send_mc_cmd(f"execute in {dim_cmd} run forceload add {wx} {wz}")
    time.sleep(0.6)
    send_mc_cmd("save-all flush")
    time.sleep(0.8)
    send_mc_cmd(f"execute in {dim_cmd} run forceload remove {wx} {wz}")

    rx = cx >> 5
    rz = cz >> 5

    chunk = None
    last_err = "file_not_found"
    found_path = ""
    for attempt in range(30):
        mca_path = find_mca_file(dim, rx, rz)
        if mca_path:
            found_path = mca_path
            try:
                region = anvil.Region.from_file(mca_path)
                chunk = anvil.Chunk.from_region(region, cx & 31, cz & 31)
                break
            except Exception as ex:
                last_err = str(ex)
        if attempt in (4, 10, 18):
            send_mc_cmd(f"execute in {dim_cmd} if block {wx} 64 {wz} air")
            send_mc_cmd("save-all flush")
        time.sleep(0.3)

    if chunk is None:
        all_mca = []
        for root, _, files in os.walk(MC_DIR):
            for fn in files:
                if fn.endswith(".mca"):
                    all_mca.append(os.path.join(root, fn))
        raise RuntimeError(f"Chunk {cx},{cz} failed ({found_path or 'no_mca'}): {last_err} | mca={all_mca[:4]}")

    grid = np.full((16, y_height, 16), "air", dtype=object)
    for x in range(16):
        for z in range(16):
            for dy in range(y_height):
                wy = y_start + dy
                try:
                    b = chunk.get_block(x, wy, z)
                    if b is not None and b.id not in ("air", "cave_air", "void_air"):
                        grid[x, dy, z] = b.id
                except Exception:
                    pass

    return greedy_mesh_3d(grid)

def build_chunk_worker(key):
    cx, cz, seed, dim = key
    try:
        regions = fetch_vanilla_chunk(cx, cz, seed, dim)
        chunk_cache[key] = regions
    except Exception as e:
        chunk_errors[key] = str(e)
    finally:
        chunk_jobs.pop(key, None)

@app.get("/")
def health():
    return {
        "status": "ok",
        "booting": is_booting,
        "seed": current_seed,
        "error": boot_error,
        "cached_chunks": len(chunk_cache),
        "log": boot_log_lines[-15:],
    }

@app.get("/chunk")
def get_chunk(
    cx: int = Query(...),
    cz: int = Query(...),
    seed: int = Query(12345),
    dim: str = Query("overworld"),
):
    global is_booting, boot_error
    with lock:
        ready = (mc_proc is not None and mc_proc.poll() is None and current_seed == seed and not is_booting)
        if not ready:
            if boot_error and not is_booting:
                err_msg = boot_error
                boot_error = None
                return JSONResponse({"ready": -1, "status": "error", "error": err_msg})
            if not is_booting:
                is_booting = True
                threading.Thread(target=boot_mc_background, args=(seed,), daemon=True).start()
            return JSONResponse({"ready": 0, "status": "warming_up"})

        key = (cx, cz, seed, dim)
        if key in chunk_cache:
            return JSONResponse({"ready": 1, "status": "ready", "cx": cx, "cz": cz, "seed": seed, "dim": dim, "regions": chunk_cache[key]})

        if key in chunk_errors:
            err = chunk_errors.pop(key)
            return JSONResponse({"ready": -1, "status": "error", "error": err})

        if key not in chunk_jobs:
            chunk_jobs[key] = True
            threading.Thread(target=build_chunk_worker, args=(key,), daemon=True).start()

        return JSONResponse({"ready": 0, "status": "generating_chunk"})
