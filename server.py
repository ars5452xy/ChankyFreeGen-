from fastapi import FastAPI, Query
from fastapi.responses import JSONResponse
import anvil
import numpy as np
import subprocess
import threading
import traceback
import socket
import struct
import shutil
import time
import os

app = FastAPI(title="VanillaChunkAPI")

MC_DIR = "/app/mc"
RCON_PASS = "fcg_secret_rcon"

mc_proc = None
current_seed = None
is_booting = False
boot_error = None
lock = threading.Lock()

def rcon_exec(cmd: str, timeout: float = 8.0, retries: int = 6) -> str:
    last_ex = None
    for attempt in range(retries):
        try:
            with socket.create_connection(("127.0.0.1", 25575), timeout=timeout) as s:
                s.settimeout(timeout)

                def write_packet(req_id: int, p_type: int, text: str):
                    body = struct.pack("<ii", req_id, p_type) + text.encode("utf-8") + b"\x00\x00"
                    s.sendall(struct.pack("<i", len(body)) + body)

                def read_packet():
                    raw_len = b""
                    while len(raw_len) < 4:
                        chunk = s.recv(4 - len(raw_len))
                        if not chunk:
                            raise ConnectionError("RCON closed")
                        raw_len += chunk
                    pkt_len = struct.unpack("<i", raw_len)[0]
                    buf = b""
                    while len(buf) < pkt_len:
                        chunk = s.recv(pkt_len - len(buf))
                        if not chunk:
                            raise ConnectionError("RCON closed")
                        buf += chunk
                    req_id, p_type = struct.unpack("<ii", buf[:8])
                    return req_id, p_type, buf[8:-2].decode("utf-8", errors="ignore")

                write_packet(1, 3, RCON_PASS)
                rid, _, _ = read_packet()
                if rid == -1:
                    raise PermissionError("RCON auth failed")

                write_packet(2, 2, cmd)
                _, _, out = read_packet()
                return out
        except Exception as ex:
            last_ex = ex
            if attempt + 1 < retries:
                time.sleep(0.5)
    raise last_ex

def prepare_mc_files(seed: int):
    os.makedirs(MC_DIR, exist_ok=True)
    jar_path = os.path.join(MC_DIR, "paper.jar")
    if not os.path.exists(jar_path):
        raise RuntimeError("paper.jar missing in /app/mc")

    with open(os.path.join(MC_DIR, "eula.txt"), "w", encoding="utf-8") as f:
        f.write("eula=true\n")

    props = (
        "server-port=25565\n"
        "server-ip=127.0.0.1\n"
        "enable-rcon=true\n"
        "rcon.ip=127.0.0.1\n"
        "rcon.port=25575\n"
        f"rcon.password={RCON_PASS}\n"
        f"level-seed={seed}\n"
        "view-distance=2\n"
        "simulation-distance=2\n"
        "max-players=1\n"
        "online-mode=false\n"
        "spawn-protection=0\n"
        "allow-nether=true\n"
    )
    with open(os.path.join(MC_DIR, "server.properties"), "w", encoding="utf-8") as f:
        f.write(props)

    with open(os.path.join(MC_DIR, "bukkit.yml"), "w", encoding="utf-8") as f:
        f.write("settings:\n  allow-end: true\n")

def stop_mc():
    global mc_proc
    if mc_proc is not None and mc_proc.poll() is None:
        try:
            rcon_exec("stop", timeout=5.0, retries=2)
            mc_proc.wait(timeout=15)
        except Exception:
            mc_proc.kill()
    mc_proc = None

def boot_mc_background(seed: int):
    global mc_proc, current_seed, is_booting, boot_error
    try:
        stop_mc()
        if current_seed != seed:
            for folder in ("world", "world_nether", "world_the_end"):
                p = os.path.join(MC_DIR, folder)
                if os.path.exists(p):
                    shutil.rmtree(p, ignore_errors=True)
            current_seed = seed

        prepare_mc_files(seed)

        log_file = open(os.path.join(MC_DIR, "latest_boot.log"), "w", encoding="utf-8")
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
            stdout=log_file,
            stderr=log_file,
        )

        for _ in range(180):
            if mc_proc.poll() is not None:
                with open(os.path.join(MC_DIR, "latest_boot.log"), "r", encoding="utf-8", errors="ignore") as f:
                    err_txt = f.read()[-300:]
                boot_error = f"Java exit {mc_proc.returncode}: {err_txt}"
                return
            try:
                res = rcon_exec("list", timeout=2.0, retries=1)
                if "players" in res.lower():
                    time.sleep(2.0)
                    boot_error = None
                    return
            except Exception:
                time.sleep(0.5)
        boot_error = "PaperMC startup timeout"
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

def fetch_vanilla_chunk(cx: int, cz: int, seed: int, dim: str):
    dim_cmd = "minecraft:overworld"
    region_dir = os.path.join(MC_DIR, "world", "region")
    y_start = -64
    y_height = 192

    if dim == "nether":
        dim_cmd = "minecraft:the_nether"
        region_dir = os.path.join(MC_DIR, "world_nether", "DIM-1", "region")
        y_start = 0
        y_height = 128
    elif dim == "end":
        dim_cmd = "minecraft:the_end"
        region_dir = os.path.join(MC_DIR, "world_the_end", "DIM1", "region")
        y_start = 0
        y_height = 128

    wx = cx * 16
    wz = cz * 16

    rcon_exec(f"execute in {dim_cmd} run forceload add {wx} {wz}")
    time.sleep(0.5)
    rcon_exec("save-all flush")
    time.sleep(0.5)
    rcon_exec(f"execute in {dim_cmd} run forceload remove {wx} {wz}")

    rx = cx >> 5
    rz = cz >> 5
    mca_path = os.path.join(region_dir, f"r.{rx}.{rz}.mca")

    chunk = None
    last_err = "file_not_found"
    for _ in range(40):
        if os.path.exists(mca_path):
            try:
                region = anvil.Region.from_file(mca_path)
                chunk = anvil.Chunk.from_region(region, cx & 31, cz & 31)
                break
            except Exception as ex:
                last_err = str(ex)
        time.sleep(0.2)

    if chunk is None:
        raise RuntimeError(f"Chunk {cx},{cz} read failed ({mca_path}): {last_err}")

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

@app.get("/")
def health():
    tail = ""
    lp = os.path.join(MC_DIR, "latest_boot.log")
    if os.path.exists(lp):
        with open(lp, "r", encoding="utf-8", errors="ignore") as f:
            tail = f.read()[-1500:]
    return {"status": "ok", "booting": is_booting, "seed": current_seed, "error": boot_error, "log": tail}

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

        try:
            regions = fetch_vanilla_chunk(cx, cz, seed, dim)
            return JSONResponse({"ready": 1, "status": "ready", "cx": cx, "cz": cz, "seed": seed, "dim": dim, "regions": regions})
        except Exception as e:
            return JSONResponse({"ready": -1, "status": "error", "error": str(e), "trace": traceback.format_exc()})
