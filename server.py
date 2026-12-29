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

BLOCK_PALETTE = [
    "stone", "bedrock", "deepslate", "cobbled_deepslate", "polished_deepslate",
    "deepslate_bricks", "deepslate_tiles", "tuff", "tuff_bricks", "polished_tuff",
    "cobblestone", "mossy_cobblestone", "stone_bricks", "mossy_stone_bricks",
    "cracked_stone_bricks", "smooth_stone", "granite", "polished_granite",
    "diorite", "polished_diorite", "andesite", "polished_andesite", "calcite",
    "smooth_basalt", "basalt", "polished_basalt", "blackstone", "gilded_blackstone",
    "polished_blackstone", "polished_blackstone_bricks", "amethyst_block",
    "budding_amethyst", "amethyst_cluster", "dripstone_block", "pointed_dripstone",
    "moss_block", "moss_carpet", "clay", "mud", "packed_mud", "mud_bricks",
    "gravel", "suspicious_gravel", "suspicious_sand", "dirt", "coarse_dirt",
    "podzol", "rooted_dirt", "dirt_path", "farmland", "grass_block", "mycelium",
    "sand", "red_sand", "sandstone", "chiseled_sandstone", "cut_sandstone",
    "smooth_sandstone", "red_sandstone", "terracotta", "orange_terracotta",
    "red_terracotta", "yellow_terracotta", "white_terracotta", "brown_terracotta",
    "light_gray_terracotta", "sculk", "sculk_vein", "sculk_catalyst",
    "sculk_sensor", "sculk_shrieker", "snow_block", "snow", "powder_snow",
    "ice", "packed_ice", "blue_ice", "water", "lava", "obsidian",
    "crying_obsidian", "magma_block", "coal_ore", "deepslate_coal_ore",
    "coal_block", "iron_ore", "deepslate_iron_ore", "raw_iron_block",
    "copper_ore", "deepslate_copper_ore", "raw_copper_block", "gold_ore",
    "deepslate_gold_ore", "gold_block", "redstone_ore", "deepslate_redstone_ore",
    "lapis_ore", "deepslate_lapis_ore", "diamond_ore", "deepslate_diamond_ore",
    "emerald_ore", "deepslate_emerald_ore", "oak_log", "oak_leaves", "oak_planks",
    "oak_fence", "birch_log", "birch_leaves", "birch_planks", "spruce_log",
    "spruce_leaves", "spruce_planks", "jungle_log", "jungle_leaves", "acacia_log",
    "acacia_leaves", "dark_oak_log", "dark_oak_leaves", "dark_oak_planks",
    "cherry_log", "cherry_leaves", "mangrove_log", "mangrove_leaves",
    "mangrove_roots", "muddy_mangrove_roots", "azalea", "flowering_azalea",
    "azalea_leaves", "flowering_azalea_leaves", "cave_vines", "cave_vines_plant",
    "glow_lichen", "spore_blossom", "big_dripleaf", "small_dripleaf",
    "hanging_roots", "vine", "lily_pad", "sugar_cane", "cactus", "dead_bush",
    "short_grass", "tall_grass", "fern", "large_fern", "sweet_berry_bush",
    "pink_petals", "brown_mushroom", "red_mushroom", "brown_mushroom_block",
    "red_mushroom_block", "mushroom_stem", "bamboo", "kelp", "kelp_plant",
    "seagrass", "tall_seagrass", "sea_pickle", "sponge", "wet_sponge",
    "prismarine", "prismarine_bricks", "dark_prismarine", "sea_lantern",
    "dandelion", "poppy", "blue_orchid", "allium", "azure_bluet", "red_tulip",
    "orange_tulip", "white_tulip", "pink_tulip", "oxeye_daisy", "cornflower",
    "lily_of_the_valley", "sunflower", "lilac", "rose_bush", "peony", "pumpkin",
    "melon", "hay_block", "cobweb", "rail", "chest", "spawner", "bookshelf",
    "crafting_table", "furnace", "torch", "soul_torch", "lantern", "soul_lantern",
    "iron_chain", "iron_bars", "bell", "campfire", "netherrack", "soul_sand",
    "soul_soil", "nether_quartz_ore", "nether_gold_ore", "ancient_debris",
    "glowstone", "shroomlight", "nether_bricks", "red_nether_bricks",
    "cracked_nether_bricks", "chiseled_nether_bricks", "nether_brick_fence",
    "nether_wart_block", "warped_wart_block", "crimson_nylium", "warped_nylium",
    "crimson_stem", "warped_stem", "crimson_fungus", "warped_fungus",
    "crimson_roots", "warped_roots", "nether_sprouts", "weeping_vines",
    "twisting_vines", "bone_block", "end_stone", "end_stone_bricks",
    "purpur_block", "purpur_pillar", "end_rod", "chorus_plant", "chorus_flower"
]
BLOCK_TO_ID = {name: i for i, name in enumerate(BLOCK_PALETTE)}

ALIASES = {
    "grass": "short_grass",
    "short_dry_grass": "short_grass",
    "tall_dry_grass": "tall_grass",
    "bush": "short_grass",
    "firefly_bush": "short_grass",
    "wildflowers": "pink_petals",
    "leaf_litter": "moss_carpet",
    "cactus_flower": "poppy",
    "open_eyeblossom": "oxeye_daisy",
    "closed_eyeblossom": "azure_bluet",
    "pale_oak_log": "birch_log",
    "pale_oak_leaves": "birch_leaves",
    "pale_moss_block": "moss_block",
    "pale_moss_carpet": "moss_carpet",
    "pale_hanging_moss": "vine",
    "chain": "iron_chain",
    "infested_stone": "stone",
    "infested_deepslate": "deepslate",
}
for k, v in ALIASES.items():
    BLOCK_TO_ID[k] = BLOCK_TO_ID[v]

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
                blk = str(grid[x, y, z])
                if blk in ("air", "cave_air", "void_air") or visited[x, y, z]:
                    continue
                if blk not in BLOCK_TO_ID:
                    continue

                y2 = y
                while y2 + 1 < sy and not visited[x, y2 + 1, z] and str(grid[x, y2 + 1, z]) == blk:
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
                blk_idx = BLOCK_TO_ID[blk]
                regions.append([blk_idx, int(x), int(y + 1), int(z), int(x2), int(y2 + 1), int(z2)])

    return regions

def split_into_pages(regions: list, max_chars: int = 19000) -> list:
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
    y_height = 256 if dim == "overworld" else 128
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
    return split_into_pages(regions, max_chars=19000)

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

