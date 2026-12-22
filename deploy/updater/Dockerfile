# PDM 更新執行器（P89）：docker CLI＋compose 外掛，透過主機的 docker.sock 執行 deploy/update.sh。
# 只有這個容器能操作 docker；後端只把更新要求寫到共用資料夾。
FROM docker:27-cli

RUN apk add --no-cache bash coreutils findutils jq python3 tar gzip curl tzdata

COPY agent.sh /usr/local/bin/agent.sh
RUN chmod +x /usr/local/bin/agent.sh

ENV TZ=Asia/Taipei
ENTRYPOINT ["agent.sh"]
