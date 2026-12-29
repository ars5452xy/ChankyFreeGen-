FROM eclipse-temurin:21-jre-jammy

RUN apt-get update && apt-get install -y python3 python3-pip curl jq && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip3 install --no-cache-dir --break-system-packages -r requirements.txt

COPY server.py .
COPY start.sh .
RUN chmod +x /app/start.sh

EXPOSE 8000
CMD ["/app/start.sh"]
