"use client";

import {
  CheckCircleOutlined,
  CloseCircleOutlined,
  CloudDownloadOutlined,
  GithubOutlined,
  LoadingOutlined,
  ReloadOutlined,
  RocketOutlined,
  UploadOutlined,
} from "@ant-design/icons";
import {
  Alert,
  App,
  Button,
  Card,
  Descriptions,
  Input,
  InputNumber,
  Modal,
  Progress,
  Space,
  Spin,
  Steps,
  Table,
  Tabs,
  Tag,
  Typography,
  Upload,
} from "antd";
import dayjs from "dayjs";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  api,
  ApiError,
  auth,
  formatSize,
  type GithubRelease,
  type SystemUpdateRow,
  type UpdateOverview,
  UPDATE_STATUS_COLOR,
  UPDATE_STEPS,
} from "@/lib/api";
import { useCurrentUser } from "@/lib/session";

const fmt = (t: string | null | undefined) =>
  t ? dayjs(t).format("YYYY-MM-DD HH:mm") : "—";
const STEP_ORDER = [
  "verify",
  "backup",
  "snapshot",
  "build",
  "switch",
  "health",
  "cleanup",
];

/** 用 XMLHttpRequest 上傳，才能顯示進度（更新包可能有 1～2 GB）。 */
function uploadPackage(
  file: File,
  onProgress: (pct: number) => void,
): Promise<SystemUpdateRow> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/system/updates/upload");
    if (auth.token)
      xhr.setRequestHeader("Authorization", `Bearer ${auth.token}`);
    xhr.upload.onprogress = (e) =>
      e.lengthComputable && onProgress(Math.round((e.loaded / e.total) * 100));
    xhr.onload = () => {
      let body: { detail?: string } | SystemUpdateRow | null = null;
      try {
        body = JSON.parse(xhr.responseText);
      } catch {
        /* 非 JSON */
      }
      if (xhr.status < 300) resolve(body as SystemUpdateRow);
      else
        reject(
          new ApiError(
            xhr.status,
            (body as { detail?: string })?.detail ||
              `上傳失敗（${xhr.status}）`,
          ),
        );
    };
    xhr.onerror = () => reject(new ApiError(0, "上傳中斷，請確認網路後重試"));
    const fd = new FormData();
    fd.append("file", file);
    xhr.send(fd);
  });
}

function PackageInfo({ u }: { u: SystemUpdateRow }) {
  return (
    <Descriptions
      size="small"
      column={1}
      bordered
      data-testid="update-package-info"
    >
      <Descriptions.Item label="版本">
        {u.from_version} → <b data-testid="update-to-version">{u.to_version}</b>
      </Descriptions.Item>
      <Descriptions.Item label="來源">
        {u.source === "github" ? "GitHub" : "上傳更新包"}：{u.package_name}（
        {formatSize(u.size)}）
      </Descriptions.Item>
      <Descriptions.Item label="commit">
        <Typography.Text code>
          {u.commit ? u.commit.slice(0, 12) : "—"}
        </Typography.Text>
      </Descriptions.Item>
      <Descriptions.Item label="SHA-256">
        <Typography.Text code copyable style={{ fontSize: 12 }}>
          {u.sha256}
        </Typography.Text>
      </Descriptions.Item>
      <Descriptions.Item label="映像">
        {u.has_images
          ? "含建置好的映像（不需連外）"
          : "主機上建置（需要能連到套件來源）"}
      </Descriptions.Item>
      <Descriptions.Item label="本版說明">
        <Typography.Paragraph
          style={{ whiteSpace: "pre-wrap", marginBottom: 0 }}
        >
          {u.notes || "—"}
        </Typography.Paragraph>
      </Descriptions.Item>
    </Descriptions>
  );
}

function Progressing({
  u,
  reconnecting,
}: {
  u: SystemUpdateRow;
  reconnecting: boolean;
}) {
  const byName = Object.fromEntries(u.steps.map((s) => [s.name, s]));
  const names = [...STEP_ORDER, ...(byName.rollback ? ["rollback"] : [])];
  const items = names.map((n) => {
    const s = byName[n];
    const status: "wait" | "process" | "finish" | "error" = !s
      ? "wait"
      : s.state === "ok"
        ? "finish"
        : s.state === "failed"
          ? "error"
          : "process";
    return {
      title: UPDATE_STEPS[n] ?? n,
      status,
      description: s?.message ? (
        <span style={{ fontSize: 12 }}>{s.message}</span>
      ) : undefined,
      icon: status === "process" ? <LoadingOutlined /> : undefined,
    };
  });
  return (
    <Card
      size="small"
      title={
        <Space>
          <RocketOutlined />
          更新到 {u.to_version}
          <Tag
            color={UPDATE_STATUS_COLOR[u.status]}
            data-testid="update-current-status"
          >
            {u.status_label}
          </Tag>
        </Space>
      }
      style={{ marginBottom: 16 }}
      data-testid="update-progress"
    >
      {u.status === "queued" && (
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 12 }}
          message={
            u.notice_minutes
              ? `已公告，預定 ${dayjs(u.queued_at).add(u.notice_minutes, "minute").format("HH:mm")} 開始更新`
              : "等待更新執行器開始（約 5 秒）"
          }
        />
      )}
      {reconnecting && (
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 12 }}
          message="系統重新啟動中…頁面會自動重試，請不要關閉"
          data-testid="update-reconnecting"
        />
      )}
      <Steps direction="vertical" size="small" items={items} />
      {u.log ? (
        <pre
          style={{
            maxHeight: 260,
            overflow: "auto",
            background: "#111",
            color: "#ddd",
            padding: 8,
            fontSize: 12,
            marginTop: 8,
          }}
        >
          {u.log.split("\n").slice(-60).join("\n")}
        </pre>
      ) : null}
    </Card>
  );
}

/** 系統更新（P89）：上傳更新包或從 GitHub 取得新版本，由主機上的更新執行器備份、更新，失敗自動還原 */
export default function SystemUpdatePage() {
  const user = useCurrentUser();
  const { message } = App.useApp();
  const [ov, setOv] = useState<UpdateOverview | null>(null);
  const [reconnecting, setReconnecting] = useState(false);
  const [pending, setPending] = useState<SystemUpdateRow | null>(null);
  const [uploadPct, setUploadPct] = useState<number | null>(null);
  const [releases, setReleases] = useState<GithubRelease[] | null>(null);
  const [ghLoading, setGhLoading] = useState(false);
  const [ghError, setGhError] = useState("");
  const [downloading, setDownloading] = useState("");
  const [startOpen, setStartOpen] = useState(false);
  const [confirm, setConfirm] = useState("");
  const [notice, setNotice] = useState<number>(0);
  const [busy, setBusy] = useState(false);
  const [newVersion, setNewVersion] = useState("");
  const startVersion = useRef<string>("");

  const load = useCallback(async () => {
    try {
      const o = await api<UpdateOverview>("/api/system/updates");
      setOv(o);
      setReconnecting(false);
      if (startVersion.current && o.version !== startVersion.current) {
        setNewVersion(o.version);
        startVersion.current = "";
      }
    } catch (e) {
      // 重新啟動期間後端會暫時連不上
      if (!(e instanceof ApiError) || e.status === 0 || e.status >= 500)
        setReconnecting(true);
      else message.error((e as Error).message);
    }
  }, [message]);

  useEffect(() => {
    if (user.role !== "admin") return;
    load();
  }, [user.role, load]);

  const active =
    ov?.current && ["queued", "running"].includes(ov.current.status);
  useEffect(() => {
    if (user.role !== "admin") return;
    const t = setInterval(load, active || reconnecting ? 3000 : 15000);
    return () => clearInterval(t);
  }, [user.role, load, active, reconnecting]);

  if (user.role !== "admin")
    return <Alert type="error" message="只有管理員可以更新系統" />;
  if (!ov)
    return reconnecting ? (
      <Alert type="warning" showIcon message="系統重新啟動中…頁面會自動重試" />
    ) : (
      <Spin />
    );

  async function checkGithub() {
    setGhLoading(true);
    setGhError("");
    try {
      const r = await api<{ releases: GithubRelease[] }>(
        "/api/system/updates/github",
      );
      setReleases(r.releases);
    } catch (e) {
      setGhError((e as Error).message);
    } finally {
      setGhLoading(false);
    }
  }

  async function downloadRelease(tag: string) {
    setDownloading(tag);
    try {
      const u = await api<SystemUpdateRow>(
        `/api/system/updates/github/${encodeURIComponent(tag)}/download`,
        { method: "POST" },
      );
      setPending(u);
      message.success(`已下載並驗證 ${u.to_version}`);
      load();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setDownloading("");
    }
  }

  async function start() {
    if (!pending) return;
    setBusy(true);
    try {
      await api(`/api/system/updates/${pending.id}/start`, {
        method: "POST",
        json: { confirm, notice_minutes: notice },
      });
      startVersion.current = ov!.version;
      setStartOpen(false);
      setPending(null);
      setConfirm("");
      message.success(
        notice
          ? `已公告，${notice} 分鐘後開始更新`
          : "已送出，更新執行器馬上開始",
      );
      load();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function cancel(id: number) {
    try {
      await api(`/api/system/updates/${id}/cancel`, { method: "POST" });
      message.success("已取消");
      if (pending?.id === id) setPending(null);
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  const agent = ov.agent;
  const canStart = !!pending && pending.status === "validated" && !active;

  return (
    <div style={{ maxWidth: 1100 }}>
      <Typography.Title level={3}>系統更新</Typography.Title>

      {newVersion && (
        <Alert
          type="success"
          showIcon
          style={{ marginBottom: 16 }}
          data-testid="update-done"
          message={`已更新到 ${newVersion}`}
          description="請重新整理頁面載入新版畫面，並到「系統狀態」確認各項目正常。"
          action={
            <Button onClick={() => window.location.reload()}>重新整理</Button>
          }
        />
      )}

      <Card size="small" style={{ marginBottom: 16 }}>
        <Space size="large" wrap>
          <span>
            目前版本 <b data-testid="update-version">{ov.version}</b>
          </span>
          <span data-testid="update-agent">
            更新執行器：
            {agent.online ? (
              <Tag icon={<CheckCircleOutlined />} color="green">
                正常
              </Tag>
            ) : (
              <Tag icon={<CloseCircleOutlined />} color="red">
                未連線
              </Tag>
            )}
          </span>
          {ov.last && (
            <span>
              上次更新：{ov.last.to_version}
              <Tag
                color={UPDATE_STATUS_COLOR[ov.last.status]}
                style={{ marginLeft: 6 }}
              >
                {ov.last.status_label}
              </Tag>
              {fmt(ov.last.finished_at)}
            </span>
          )}
          <Button size="small" icon={<ReloadOutlined />} onClick={load}>
            重新整理
          </Button>
        </Space>
        {!agent.online && (
          <Alert
            type="warning"
            showIcon
            style={{ marginTop: 12 }}
            message={agent.hint}
          />
        )}
      </Card>

      {ov.current && (
        <>
          <Progressing u={ov.current} reconnecting={reconnecting} />
          {ov.current.status === "queued" && (
            <Button
              danger
              onClick={() => cancel(ov.current!.id)}
              style={{ marginTop: -8, marginBottom: 16 }}
              data-testid="update-cancel"
            >
              取消這次更新
            </Button>
          )}
        </>
      )}

      {!active && (
        <Card size="small" style={{ marginBottom: 16 }}>
          <Tabs
            items={[
              {
                key: "upload",
                label: (
                  <span>
                    <UploadOutlined /> 上傳更新包
                  </span>
                ),
                children: (
                  <Space direction="vertical" style={{ width: "100%" }}>
                    <Typography.Text type="secondary">
                      主機不能連外時使用：由 IT 在有網路的電腦執行
                      deploy/make-update-package.sh 產生
                      pdm-update-版號.tar.gz（上限 {ov.max_mb} MB）。
                    </Typography.Text>
                    <Upload
                      accept=".gz,.tgz"
                      showUploadList={false}
                      beforeUpload={(file) => {
                        setUploadPct(0);
                        uploadPackage(file, setUploadPct)
                          .then((u) => {
                            setPending(u);
                            message.success(`更新包驗證通過：${u.to_version}`);
                            load();
                          })
                          .catch((e) => message.error((e as Error).message))
                          .finally(() => setUploadPct(null));
                        return false;
                      }}
                    >
                      <Button
                        icon={<UploadOutlined />}
                        loading={uploadPct !== null}
                        data-testid="update-upload"
                      >
                        選擇更新包
                      </Button>
                    </Upload>
                    {uploadPct !== null && (
                      <Progress percent={uploadPct} status="active" />
                    )}
                  </Space>
                ),
              },
              {
                key: "github",
                label: (
                  <span>
                    <GithubOutlined /> GitHub 新版本
                  </span>
                ),
                children: (
                  <Space direction="vertical" style={{ width: "100%" }}>
                    <Space>
                      <Button
                        icon={<ReloadOutlined />}
                        loading={ghLoading}
                        onClick={checkGithub}
                        data-testid="update-github-check"
                      >
                        檢查新版本
                      </Button>
                      <Typography.Text type="secondary">
                        來源：{ov.github_repo}
                      </Typography.Text>
                    </Space>
                    {ghError && (
                      <Alert type="error" showIcon message={ghError} />
                    )}
                    {releases && (
                      <Table
                        size="small"
                        rowKey="tag"
                        dataSource={releases}
                        pagination={false}
                        locale={{ emptyText: "沒有找到任何版本" }}
                        expandable={{
                          expandedRowRender: (r) => (
                            <div style={{ whiteSpace: "pre-wrap" }}>
                              {r.notes || "（沒有說明）"}
                            </div>
                          ),
                        }}
                        columns={[
                          {
                            title: "版本",
                            dataIndex: "version",
                            render: (v: string, r) => (
                              <Space>
                                <b>{v}</b>
                                {r.newer ? (
                                  <Tag color="green">可更新</Tag>
                                ) : v === ov.version ? (
                                  <Tag>目前版本</Tag>
                                ) : (
                                  <Tag>較舊</Tag>
                                )}
                                {r.prerelease && (
                                  <Tag color="orange">測試版</Tag>
                                )}
                              </Space>
                            ),
                          },
                          { title: "名稱", dataIndex: "name" },
                          {
                            title: "發布日期",
                            dataIndex: "published_at",
                            render: (t: string | null) => fmt(t),
                          },
                          {
                            title: "大小",
                            dataIndex: "size",
                            render: (s: number | null) =>
                              s ? formatSize(s) : "—",
                          },
                          {
                            title: "",
                            render: (_: unknown, r) =>
                              r.newer ? (
                                <Button
                                  size="small"
                                  type="primary"
                                  icon={<CloudDownloadOutlined />}
                                  disabled={!r.asset || !r.has_sha256}
                                  loading={downloading === r.tag}
                                  onClick={() => downloadRelease(r.tag)}
                                >
                                  {r.asset && r.has_sha256
                                    ? "下載並驗證"
                                    : "沒有更新包"}
                                </Button>
                              ) : null,
                          },
                        ]}
                      />
                    )}
                  </Space>
                ),
              },
            ]}
          />
          {pending && (
            <div style={{ marginTop: 16 }}>
              <Alert
                type="success"
                showIcon
                style={{ marginBottom: 12 }}
                message="更新包驗證通過：檔案檢查碼都正確，版本比目前新"
              />
              <PackageInfo u={pending} />
              <Space style={{ marginTop: 12 }}>
                <Button
                  type="primary"
                  icon={<RocketOutlined />}
                  disabled={!canStart || !agent.online}
                  onClick={() => setStartOpen(true)}
                  data-testid="update-start"
                >
                  開始更新
                </Button>
                <Button onClick={() => cancel(pending.id)}>不要更新</Button>
                {!agent.online && (
                  <Typography.Text type="danger">
                    更新執行器未連線，無法開始
                  </Typography.Text>
                )}
              </Space>
            </div>
          )}
        </Card>
      )}

      <Card size="small" title="更新紀錄">
        <Table<SystemUpdateRow>
          size="small"
          rowKey="id"
          dataSource={ov.history}
          pagination={{ pageSize: 10, hideOnSinglePage: true }}
          expandable={{
            rowExpandable: (r) => !!(r.error || r.steps.length || r.notes),
            expandedRowRender: (r) => (
              <Space direction="vertical" style={{ width: "100%" }}>
                {r.error && (
                  <Alert
                    type={r.status === "rolled_back" ? "warning" : "error"}
                    showIcon
                    message={r.error}
                  />
                )}
                {r.steps.map((s) => (
                  <div key={s.name}>
                    {s.state === "ok" ? "✔" : s.state === "failed" ? "✘" : "…"}{" "}
                    {UPDATE_STEPS[s.name] ?? s.name} {s.message}
                  </div>
                ))}
                {r.notes && (
                  <Typography.Text type="secondary">
                    本版說明：{r.notes}
                  </Typography.Text>
                )}
              </Space>
            ),
          }}
          columns={[
            {
              title: "時間",
              dataIndex: "created_at",
              render: (t: string) => fmt(t),
              width: 150,
            },
            {
              title: "來源",
              dataIndex: "source",
              render: (s: string) => (s === "github" ? "GitHub" : "上傳"),
              width: 70,
            },
            {
              title: "版本",
              render: (_: unknown, r) => `${r.from_version} → ${r.to_version}`,
            },
            {
              title: "結果",
              dataIndex: "status",
              render: (s: SystemUpdateRow["status"], r) => (
                <Tag color={UPDATE_STATUS_COLOR[s]}>{r.status_label}</Tag>
              ),
            },
            {
              title: "完成",
              dataIndex: "finished_at",
              render: (t: string | null) => fmt(t),
              width: 150,
            },
            { title: "執行人", dataIndex: "requested_by" },
          ]}
        />
      </Card>

      <Modal
        open={startOpen}
        title={`更新到 ${pending?.to_version ?? ""}`}
        okText="開始更新"
        okButtonProps={{
          danger: true,
          disabled: confirm.trim() !== ov.confirm_text,
          loading: busy,
          ...({ "data-testid": "update-start-ok" } as Record<string, string>),
        }}
        onOk={start}
        onCancel={() => setStartOpen(false)}
      >
        <Space direction="vertical" style={{ width: "100%" }}>
          <Alert
            type="info"
            showIcon
            message="更新流程"
            description={
              <ol style={{ paddingLeft: 18, margin: 0 }}>
                <li>先完整備份資料庫與檔案，備份失敗就不更新。</li>
                <li>
                  建置新版時舊版照常運作；重新啟動約 1～3 分鐘網頁會連不上。
                </li>
                <li>
                  任何一步失敗都會自動還原到 {ov.version}（程式與資料庫）。
                </li>
              </ol>
            }
          />
          <Space>
            提前公告
            <InputNumber
              min={0}
              max={240}
              value={notice}
              onChange={(v) => setNotice(Number(v) || 0)}
              data-testid="update-notice"
            />
            分鐘（0＝馬上開始；同仁畫面上方會出現停機公告）
          </Space>
          <div>
            請輸入「<b>{ov.confirm_text}</b>」確認：
            <Input
              value={confirm}
              onChange={(e) => setConfirm(e.target.value)}
              data-testid="update-confirm"
              style={{ marginTop: 4 }}
            />
          </div>
        </Space>
      </Modal>
    </div>
  );
}
