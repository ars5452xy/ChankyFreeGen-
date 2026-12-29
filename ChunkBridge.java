from fastapi import FastAPI, Query
from fastapi.responses import Response
import numpy as np
import requests
import subprocess
import threading
import shutil
import json
import time
import os

app = FastAPI(title="VanillaChunkAPI")

MC_DIR = "/app/mc"
BRIDGE_HOST = "127.0.0.1"
BRIDGE_PORT = 8081

mc_proc = None
current_seed = None
is_booting = False
boot_error = None
boot_log_lines = []

chunk_cache = {}
chunk_jobs = {}
chunk_errors = {}
lock = threading.Lock()

def compact_json(obj) -> Response:
    raw = json.dumps(obj, separators=(",", ":"), ensure_ascii=False)
    return Response(content=raw, media_type="application/json")

def send_mc_cmd(cmd: str):
    if mc_proc is not None and mc_proc.poll() is None and mc_proc.stdin is not None:
        mc_proc.stdin.write(cmd + "\n")
        mc_proc.stdin.flush()

def prepare_mc_files(seed: int):
    os.makedirs(MC_DIR, exist_ok=True)
    with open(os.path.join(MC_DIR, "eula.txt"), "w", encoding="utf-8") as f:
        f.write("eula=true\n")

    props = (
        "server-port=25565\n"
        "level-name=world\n"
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
                if len(boot_log_lines) > 50:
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
                if len(boot_log_lines) > 50:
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

def split_into_pages(regions: list, max_chars: int = 18000) -> list:
    if not regions:
        return [[]]
    pages = []
    cur = []
    cur_len = 120
    for r in regions:
        r_len = len(json.dumps(r, separators=(",", ":"))) + 1
        if cur and cur_len + r_len > max_chars:
            pages.append(cur)
            cur = [r]
            cur_len = 120 + r_len
        else:
            cur.append(r)
            cur_len += r_len
    if cur:
        pages.append(cur)
    return pages

def fetch_vanilla_chunk(cx: int, cz: int, seed: int, dim: str):
    y_height = 192 if dim == "overworld" else 128
    base_url = f"http://{BRIDGE_HOST}:{BRIDGE_PORT}/raw"
    try:
        resp = requests.get(base_url, params={"cx": cx, "cz": cz, "dim": dim}, timeout=30)
        resp.raise_for_status()
    except Exception as ex:
        plug_logs = [l for l in boot_log_lines if "ChunkBridge" in l or "ERROR" in l or "Exception" in l]
        raise RuntimeError(f"Bridge err: {ex} | logs: {' || '.join(plug_logs[-4:])}")

    txt = resp.text
    if txt.startswith("ERR:"):
        raise RuntimeError(txt)

    lines = txt.splitlines()
    expected = 16 * y_height * 16
    if len(lines) < expected:
        raise RuntimeError(f"Incomplete chunk dump: {len(lines)}/{expected}")

    grid = np.array(lines[:expected], dtype=object).reshape((16, y_height, 16))
    regions = greedy_mesh_3d(grid)
    return split_into_pages(regions, max_chars=18000)

def build_chunk_worker(key):
    cx, cz, seed, dim = key
    try:
        pages = fetch_vanilla_chunk(cx, cz, seed, dim)
        chunk_cache[key] = pages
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
        "log": boot_log_lines[-20:],
    }

@app.get("/chunk")
def get_chunk(
    cx: int = Query(...),
    cz: int = Query(...),
    seed: int = Query(12345),
    dim: str = Query("overworld"),
    page: int = Query(0),
):
    global is_booting, boot_error
    with lock:
        ready = (mc_proc is not None and mc_proc.poll() is None and current_seed == seed and not is_booting)
        if not ready:
            if boot_error and not is_booting:
                err_msg = boot_error
                boot_error = None
                return compact_json({"ready": -1, "status": "error", "error": err_msg})
            if not is_booting:
                is_booting = True
                threading.Thread(target=boot_mc_background, args=(seed,), daemon=True).start()
            return compact_json({"ready": 0, "status": "warming_up"})

        key = (cx, cz, seed, dim)
        if key in chunk_cache:
            pages = chunk_cache[key]
            total = len(pages)
            idx = max(0, min(page, total - 1))
            return compact_json({
                "ready": 1,
                "cx": cx,
                "cz": cz,
                "page": idx,
                "pages": total,
                "regions": pages[idx],
            })

        if key in chunk_errors:
            err = chunk_errors.pop(key)
            return compact_json({"ready": -1, "status": "error", "error": err})

        if key not in chunk_jobs:
            chunk_jobs[key] = True
            threading.Thread(target=build_chunk_worker, args=(key,), daemon=True).start()

        return compact_json({"ready": 0, "status": "generating_chunk"})
