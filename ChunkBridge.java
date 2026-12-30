package fcg;

import com.sun.net.httpserver.HttpServer;
import org.bukkit.Bukkit;
import org.bukkit.Chunk;
import org.bukkit.World;
import org.bukkit.WorldCreator;
import org.bukkit.plugin.java.JavaPlugin;

import java.io.ByteArrayOutputStream;
import java.io.DataOutputStream;
import java.io.File;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedList;
import java.util.List;
import java.util.Map;
import java.util.concurrent.Callable;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

public class ChunkBridge extends JavaPlugin {
    private HttpServer server;
    private final LinkedList<String> loadedWorlds = new LinkedList<>();
    private final Object worldLock = new Object();

    @Override
    public void onEnable() {
        try {
            server = HttpServer.create(new InetSocketAddress(8081), 0);
            server.createContext("/rawbin", exchange -> {
                try {
                    Map<String, String> params = parseQuery(exchange.getRequestURI().getQuery());
                    int cx = Integer.parseInt(params.getOrDefault("cx", "0"));
                    int cz = Integer.parseInt(params.getOrDefault("cz", "0"));
                    long seed = Long.parseLong(params.getOrDefault("seed", "12345"));
                    String dim = params.getOrDefault("dim", "overworld");

                    final int yStart = "overworld".equals(dim) ? -64 : 0;
                    final int yHeight = "overworld".equals(dim) ? 320 : ("end".equals(dim) ? 256 : 128);

                    CompletableFuture<Chunk> chunkFuture = Bukkit.getScheduler().callSyncMethod(this, (Callable<CompletableFuture<Chunk>>) () -> {
                        World w = getOrCreateSeedWorld(seed, dim);
                        if (w == null) return CompletableFuture.completedFuture(null);
                        return w.getChunkAtAsync(cx, cz, true);
                    }).get(60, TimeUnit.SECONDS);

                    Chunk chunk = chunkFuture.get(75, TimeUnit.SECONDS);
                    if (chunk == null) throw new RuntimeException("world_null");

                    byte[] payload = Bukkit.getScheduler().callSyncMethod(this, (Callable<byte[]>) () -> {
                        List<String> palette = new ArrayList<>();
                        Map<String, Integer> palMap = new HashMap<>();
                        palette.add("air");
                        palMap.put("air", 0);

                        short[] voxels = new short[16 * yHeight * 16];
                        int idx = 0;
                        for (int x = 0; x < 16; x++) {
                            for (int dy = 0; dy < yHeight; dy++) {
                                int wy = yStart + dy;
                                for (int z = 0; z < 16; z++) {
                                    String raw = chunk.getBlock(x, wy, z).getBlockData().getAsString(true);
                                    if (raw.startsWith("minecraft:")) raw = raw.substring(10);
                                    String baseId = raw;
                                    int br = raw.indexOf('[');
                                    if (br != -1) baseId = raw.substring(0, br);

                                    if ("air".equals(baseId) || "cave_air".equals(baseId) || "void_air".equals(baseId) || "structure_void".equals(baseId) || "light".equals(baseId)) {
                                        voxels[idx++] = 0;
                                    } else {
                                        Integer pid = palMap.get(raw);
                                        if (pid == null) {
                                            pid = palette.size();
                                            palette.add(raw);
                                            palMap.put(raw, pid);
                                        }
                                        voxels[idx++] = pid.shortValue();
                                    }
                                }
                            }
                        }

                        ByteArrayOutputStream baos = new ByteArrayOutputStream(voxels.length * 2 + 2048);
                        DataOutputStream dos = new DataOutputStream(baos);
                        dos.writeShort(palette.size());
                        for (String p : palette) {
                            byte[] pb = p.getBytes(StandardCharsets.UTF_8);
                            dos.writeShort(pb.length);
                            dos.write(pb);
                        }
                        for (short v : voxels) dos.writeShort(v);
                        dos.flush();
                        return baos.toByteArray();
                    }).get(30, TimeUnit.SECONDS);

                    exchange.getResponseHeaders().set("Content-Type", "application/octet-stream");
                    exchange.sendResponseHeaders(200, payload.length);
                    try (OutputStream os = exchange.getResponseBody()) { os.write(payload); }
                } catch (Exception e) {
                    byte[] err = ("ERR:" + e.toString()).getBytes(StandardCharsets.UTF_8);
                    exchange.sendResponseHeaders(500, err.length);
                    try (OutputStream os = exchange.getResponseBody()) { os.write(err); }
                }
            });
            server.setExecutor(Executors.newFixedThreadPool(4));
            server.start();
            getLogger().info("ChunkBridge BlockData listener started on port 8081");
        } catch (Throwable e) {
            getLogger().severe("ChunkBridge startup failed: " + e.toString());
        }
    }

    private World getOrCreateSeedWorld(long seed, String dim) {
        synchronized (worldLock) {
            String safeSeed = String.valueOf(seed).replace("-", "m");
            String wName = "fcg_" + safeSeed + "_" + dim;
            World existing = Bukkit.getWorld(wName);
            if (existing != null) {
                loadedWorlds.remove(wName);
                loadedWorlds.addLast(wName);
                return existing;
            }
            while (loadedWorlds.size() >= 3) {
                String oldest = loadedWorlds.removeFirst();
                World oldW = Bukkit.getWorld(oldest);
                if (oldW != null) Bukkit.unloadWorld(oldW, false);
                deleteDir(new File(Bukkit.getWorldContainer(), oldest));
            }
            World.Environment env = World.Environment.NORMAL;
            if ("nether".equals(dim)) env = World.Environment.NETHER;
            else if ("end".equals(dim)) env = World.Environment.THE_END;

            WorldCreator wc = new WorldCreator(wName);
            wc.seed(seed);
            wc.environment(env);
            World created = wc.createWorld();
            if (created != null) {
                created.setAutoSave(false);
                loadedWorlds.addLast(wName);
            }
            return created;
        }
    }

    private void deleteDir(File dir) {
        if (dir == null || !dir.exists()) return;
        File[] files = dir.listFiles();
        if (files != null) {
            for (File f : files) {
                if (f.isDirectory()) deleteDir(f);
                else f.delete();
            }
        }
        dir.delete();
    }

    @Override
    public void onDisable() { if (server != null) server.stop(0); }

    private Map<String, String> parseQuery(String q) {
        Map<String, String> map = new HashMap<>();
        if (q == null) return map;
        String[] pairs = q.split(String.valueOf((char) 38));
        for (String pair : pairs) {
            String[] kv = pair.split("=", 2);
            if (kv.length == 2) map.put(kv[0], kv[1]);
        }
        return map;
    }
}
