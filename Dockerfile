FROM eclipse-temurin:25-jdk

RUN apt-get update && apt-get install -y python3 python3-pip curl jq unzip && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip3 install --no-cache-dir --break-system-packages -r requirements.txt

RUN mkdir -p /app/mc/plugins /app/plugin_src/fcg /app/plugin_build && \
    UA="Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36" && \
    HOST="fill.papermc.io" && \
    BASE="https://${HOST}/v3/projects/paper" && \
    VER=$(curl -fsSL -A "$UA" "$BASE" | jq -r '[.versions | to_entries[].value[]] | map(select(startswith("26.2"))) | sort_by(split(".") | map(tonumber? // 0)) | last') && \
    echo "=== INSTALLED PAPER VERSION: $VER ===" && \
    DL_URL=$(curl -fsSL -A "$UA" "${BASE}/versions/${VER}/builds/latest" | jq -r '.downloads["server:default"].url') && \
    curl -fsSL -A "$UA" -o /app/mc/paper.jar "$DL_URL" && \
    unzip -tq /app/mc/paper.jar

COPY ChunkBridge.java /app/plugin_src/fcg/ChunkBridge.java
COPY plugin.yml /app/plugin_src/plugin.yml
COPY server.py /app/server.py

RUN cd /app/mc && java -Dpaperclip.patchonly=true -jar paper.jar || true && \
    CP=$(find /app/mc -name "*.jar" | tr '\n' ':') && \
    javac -cp "$CP" -d /app/plugin_build /app/plugin_src/fcg/ChunkBridge.java && \
    cp /app/plugin_src/plugin.yml /app/plugin_build/plugin.yml && \
    jar cf /app/mc/plugins/ChunkBridge.jar -C /app/plugin_build .

EXPOSE 8000
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8000"]
