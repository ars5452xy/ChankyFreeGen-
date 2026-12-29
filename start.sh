#!/bin/bash
set -e

mkdir -p /app/mc
cd /app/mc

if [ ! -f "paper.jar" ]; then
    echo "Fetching latest PaperMC build..."
    VER=$(curl -s https://papermc.io | jq -r '.versions[-1]')
    BUILD=$(curl -s "https://papermc.io{VER}/builds" | jq -r '.builds[-1].build')
    JAR_NAME=$(curl -s "https://papermc.io{VER}/builds" | jq -r '.builds[-1].downloads.application.name')
    echo "Downloading Paper ${VER} build ${BUILD}..."
    curl -s -o paper.jar "https://papermc.io{VER}/builds/${BUILD}/downloads/${JAR_NAME}"
fi

echo "eula=true" > eula.txt

cat <<EOF > server.properties
server-port=25565
enable-rcon=true
rcon.port=25575
rcon.password=fcg_secret_rcon
level-seed=12345
view-distance=2
simulation-distance=2
max-players=1
online-mode=false
spawn-protection=0
allow-nether=true
EOF

mkdir -p config
cat <<EOF > bukkit.yml
settings:
  allow-end: true
EOF

cd /app
exec uvicorn server:app --host 0.0.0.0 --port 8000
