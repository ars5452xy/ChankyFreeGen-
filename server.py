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
