# PDM 每日備份：PostgreSQL（pg_dump）＋ 檔案（增量複製）→ NAS
# 主版號要和 docker-compose.yml 的資料庫（pgvector/pgvector:pg16）一致，pg_dump／pg_restore 才相容
FROM postgres:16-alpine

# minio-client 只在改用外部 S3 儲存時需要（預設是本機儲存，用 cp 增量複製）
RUN apk add --no-cache bash curl jq tzdata ca-certificates coreutils findutils \
 && (apk add --no-cache minio-client || echo "略過 minio-client")

COPY backup.sh restore-inner.sh entrypoint.sh /usr/local/bin/
RUN chmod +x /usr/local/bin/backup.sh /usr/local/bin/restore-inner.sh /usr/local/bin/entrypoint.sh

ENV TZ=Asia/Taipei
ENTRYPOINT ["entrypoint.sh"]
CMD ["cron"]
