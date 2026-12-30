package fcg;

import com.sun.net.httpserver.HttpServer;
import org.bukkit.Bukkit;
import org.bukkit.Chunk;
import org.bukkit.World;
import org.bukkit.plugin.java.JavaPlugin;

import java.io.ByteArrayOutputStream;
import java.io.DataOutputStream;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.Callable;

public class ChunkBridge extends JavaPlugin {
    private HttpServer server;

    @Override
    public void onEnable() {
        try {
            server = HttpServer.create(new InetSocketAddress(8081), 0);
            server.createContext("/rawbin", exchange -> {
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
                    final int yHeight = "overworld".equals(dim) ? 320 : ("end".equals(dim) ? 256 : 128);

                    byte[] payload = Bukkit.getScheduler().callSyncMethod(this, (Callable<byte[]>) () -> {
                        World w = Bukkit.getWorld(targetWorld);
                        if (w == null) return "ERR:world_null".getBytes(StandardCharsets.UTF_8);
                        Chunk chunk = w.getChunkAt(cx, cz);

                        List<String> palette = new ArrayList<>();
                        Map<String, Integer> palMap = new HashMap<>();
                        palette.add("air");
                        palMap.put("air", 0);

                        byte[] voxels = new byte[16 * yHeight * 16];
                        int idx = 0;
                        for (int x = 0; x < 16; x++) {
                            for (int dy = 0; dy < yHeight; dy++) {
                                int wy = yStart + dy;
                                for (int z = 0; z < 16; z++) {
                                    String id = chunk.getBlock(x, wy, z).getType().getKey().getKey();
                                    if ("cave_air".equals(id) || "void_air".equals(id)) {
                                        voxels[idx++] = 0;
                                    } else {
                                        Integer pid = palMap.get(id);
                                        if (pid == null) {
                                            pid = palette.size();
                                            if (pid > 254) pid = 1;
                                            else {
                                                palette.add(id);
                                                palMap.put(id, pid);
                                            }
                                        }
                                        voxels[idx++] = pid.byteValue();
                                    }
                                }
                            }
                        }

                        ByteArrayOutputStream baos = new ByteArrayOutputStream(voxels.length + 512);
                        DataOutputStream dos = new DataOutputStream(baos);
                        dos.writeShort(palette.size());
                        for (String p : palette) {
                            byte[] pb = p.getBytes(StandardCharsets.UTF_8);
                            dos.writeShort(pb.length);
                            dos.write(pb);
                        }
                        dos.write(voxels);
                        dos.flush();
                        return baos.toByteArray();
                    }).get();

                    exchange.getResponseHeaders().set("Content-Type", "application/octet-stream");
                    exchange.sendResponseHeaders(200, payload.length);
                    try (OutputStream os = exchange.getResponseBody()) {
                        os.write(payload);
                    }
                } catch (Exception e) {
                    byte[] err = ("ERR:" + e.getMessage()).getBytes(StandardCharsets.UTF_8);
                    exchange.sendResponseHeaders(500, err.length);
                    try (OutputStream os = exchange.getResponseBody()) {
                        os.write(err);
                    }
                }
            });
            server.setExecutor(null);
            server.start();
            getLogger().info("ChunkBridge binary listener started on port 8081");
        } catch (Throwable e) {
            getLogger().severe("ChunkBridge startup failed: " + e.toString());
            e.printStackTrace();
        }
    }

    @Override
    public void onDisable() {
        if (server != null) server.stop(0);
    }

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
