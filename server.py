package fcg;

import com.sun.net.httpserver.HttpServer;
import org.bukkit.Bukkit;
import org.bukkit.Chunk;
import org.bukkit.World;
import org.bukkit.plugin.java.JavaPlugin;

import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.HashMap;
import java.util.Map;
import java.util.concurrent.Callable;

public class ChunkBridge extends JavaPlugin {
    private HttpServer server;

    @Override
    public void onEnable() {
        try {
            server = HttpServer.create(new InetSocketAddress("127.0.0.1", 8081), 0);
            server.createContext("/raw", exchange -> {
                try {
                    Map<String, String> params = parseQuery(exchange.getRequestURI().getQuery());
                    int cx = Integer.parseInt(params.getOrDefault("cx", "0"));
                    int cz = Integer.parseInt(params.getOrDefault("cz", "0"));
                    String dim = params.getOrDefault("dim", "overworld");

                    String worldName = "world";
                    if ("nether".equals(dim)) worldName = "world_nether";
                    else if ("end".equals(dim)) worldName = "world_the_end";

                    final String targetWorld = worldName;
                    final int yStart = "overworld".equals(dim) ? -64 : 0;
                    final int yHeight = "overworld".equals(dim) ? 192 : 128;

                    String rawBlocks = Bukkit.getScheduler().callSyncMethod(this, (Callable<String>) () -> {
                        World w = Bukkit.getWorld(targetWorld);
                        if (w == null) return "ERR:world_null";
                        Chunk chunk = w.getChunkAt(cx, cz);
                        StringBuilder sb = new StringBuilder(16 * yHeight * 16 * 12);
                        for (int x = 0; x < 16; x++) {
                            for (int dy = 0; dy < yHeight; dy++) {
                                int wy = yStart + dy;
                                for (int z = 0; z < 16; z++) {
                                    String id = chunk.getBlock(x, wy, z).getType().getKey().getKey();
                                    sb.append(id).append('\n');
                                }
                            }
                        }
                        return sb.toString();
                    }).get();

                    byte[] bytes = rawBlocks.getBytes(StandardCharsets.UTF_8);
                    exchange.getResponseHeaders().set("Content-Type", "text/plain; charset=utf-8");
                    exchange.sendResponseHeaders(200, bytes.length);
                    try (OutputStream os = exchange.getResponseBody()) {
                        os.write(bytes);
                    }
                } catch (Exception e) {
                    byte[] err = ("ERR:" + e.getMessage()).getBytes(StandardCharsets.UTF_8);
                    exchange.sendResponseHeaders(500, err.length);
                    try (OutputStream os = exchange.getResponseBody()) {
                        os.write(err);
                    }
                }
            });
            server.start();
            getLogger().info("ChunkBridge HTTP listener started on 127.0.0.1:8081");
        } catch (Exception e) {
            getLogger().severe("Failed to start ChunkBridge: " + e.getMessage());
        }
    }

    @Override
    public void onDisable() {
        if (server != null) server.stop(0);
    }

    private Map<String, String> parseQuery(String q) {
        Map<String, String> map = new HashMap<>();
        if (q == null) return map;
        for (String pair : q.split("&")) {
            String[] kv = pair.split("=", 2);
            if (kv.length == 2) map.put(kv[0], kv[1]);
        }
        return map;
    }
}
from fastapi import FastAPI, Query
from fastapi.responses import JSONResponse
import numpy as np
import requests
import subprocess
import threading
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

def fetch_vanilla_chunk(cx: int, cz: int, seed: int, dim: str):
    y_height = 192 if dim == "overworld" else 128
    resp = requests.get(f"http://127.0.0{cx}&cz={cz}&dim={dim}", timeout=30)
    resp.raise_for_status()
    txt = resp.text
    if txt.startswith("ERR:"):
        raise RuntimeError(txt)

    lines = txt.splitlines()
    expected = 16 * y_height * 16
    if len(lines) < expected:
        raise RuntimeError(f"Incomplete chunk dump: {len(lines)}/{expected}")

    grid = np.array(lines[:expected], dtype=object).reshape((16, y_height, 16))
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
