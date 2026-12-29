FROM eclipse-temurin:25-jre

RUN apt-get update && apt-get install -y python3 python3-pip curl jq unzip && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip3 install --no-cache-dir --break-system-packages -r requirements.txt

RUN mkdir -p /app/mc && \
    UA="Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36" && \
    HOST="fill.papermc.io" && \
    BASE="https://${HOST}/v3/projects/paper" && \
    VER=$(curl -fsSL -A "$UA" "$BASE" | jq -r '.versions | to_entries | map(.value[]) | last') && \
    echo "Latest PaperMC version: $VER" && \
    DL_URL=$(curl -fsSL -A "$UA" "${BASE}/versions/${VER}/builds/latest" | jq -r '.downloads["server:default"].url') && \
    echo "Downloading from: $DL_URL" && \
    curl -fsSL -A "$UA" -o /app/mc/paper.jar "$DL_URL" && \
    unzip -tq /app/mc/paper.jar

COPY server.py .

EXPOSE 8000
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8000"]
