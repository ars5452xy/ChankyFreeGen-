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
            server = HttpServer.create(new InetSocketAddress(8081), 0);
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
                    final int yHeight = "overworld".equals(dim) ? 320 : ("end".equals(dim) ? 256 : 128);

                    String rawBlocks = Bukkit.getScheduler().callSyncMethod(this, (Callable<String>) () -> {
                        World w = Bukkit.getWorld(targetWorld);
                        if (w == null) return "ERR:world_null";
                        Chunk chunk = w.getChunkAt(cx, cz);
                        StringBuilder sb = new StringBuilder(16 * yHeight * 16 * 14);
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
            server.setExecutor(null);
            server.start();
            getLogger().info("ChunkBridge HTTP listener started on port 8081");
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
