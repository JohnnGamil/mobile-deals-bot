# The bot on a free server (Railway and the like): answers people all day, reads the stores while the laptop is off.
# Settings come from the service's variables; deploy/railway.py sets them.
FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt requirements-server.txt ./
RUN pip install --no-cache-dir -r requirements-server.txt
COPY . .
RUN python -m compileall -q pricebot && sed -i 's/\r$//' deploy/run.sh
# 0.5 GB machine: few heap arenas, charts drawn by a process that goes away, scratch files off the volume
ENV PYTHONUNBUFFERED=1 PYTHONIOENCODING=utf-8 MALLOC_ARENA_MAX=2 MALLOC_TRIM_THRESHOLD_=100000 CHARTS_APART=1 \
    RUNNER=server ROLE=main DB_PATH=/data/pricebot.db DB_WAL=1 WORK_DIR=/tmp/pricebot WEBAPP_DIR= \
    CRAWL_MINUTES=60 STORE_BUDGET=300 SERVERS_FROM_ENV_FILE=0 PORT=8080
EXPOSE 8080
CMD ["sh", "deploy/run.sh"]
