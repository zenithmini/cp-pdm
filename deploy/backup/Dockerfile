# PDM 每日備份：PostgreSQL（pg_dump）＋ MinIO 檔案（mc mirror）→ NAS
# 主版號要和 docker-compose.yml 的資料庫（pgvector/pgvector:pg16）一致，pg_dump／pg_restore 才相容
FROM postgres:16-alpine

RUN apk add --no-cache bash curl jq tzdata ca-certificates coreutils findutils \
 && (apk add --no-cache minio-client \
     || (ARCH=$(uname -m | sed 's/x86_64/amd64/;s/aarch64/arm64/') \
         && curl -fsSL "https://dl.min.io/client/mc/release/linux-${ARCH}/mc" -o /usr/local/bin/mc \
         && chmod +x /usr/local/bin/mc))

COPY backup.sh restore-inner.sh entrypoint.sh /usr/local/bin/
RUN chmod +x /usr/local/bin/backup.sh /usr/local/bin/restore-inner.sh /usr/local/bin/entrypoint.sh

ENV TZ=Asia/Taipei
ENTRYPOINT ["entrypoint.sh"]
CMD ["cron"]
