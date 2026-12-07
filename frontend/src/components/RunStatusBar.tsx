import { useCallback, useEffect, useRef, useState } from "react";
import { Badge, Button, Drawer, Space, Tag, Tooltip, Typography, theme } from "antd";
import { api } from "../api";
import type { PendingItem, RunStatus } from "../types";

const { Text } = Typography;

interface Props {
  ready: boolean;
  scanId?: string;
  refreshTrigger: number;
  onNavigate: (page: string) => void;
}

function stagePage(stage?: string): string {
  if (stage === "match") return "match";
  if (stage === "preview" || stage === "execute" || stage === "done") return "templates";
  return "scan";
}

function statusSignature(status: RunStatus | null): string {
  if (!status) return "";
  return JSON.stringify({
    id: status.run?.id ?? "",
    stage: status.run?.stage ?? "",
    stage_label: status.run?.stage_label ?? "",
    locked: Boolean(status.locked),
    open: status.pending.open,
    blocking: status.pending.blocking,
  });
}

/** 顶栏右侧紧凑的“本次运行”状态胶囊 + “待人工处理”抽屉，独立轮询不带动整页重绘。 */
export default function RunStatusBar({
  ready,
  scanId,
  refreshTrigger,
  onNavigate,
}: Props) {
  const { token } = theme.useToken();
  const [runStatus, setRunStatus] = useState<RunStatus | null>(null);
  const [pendingOpen, setPendingOpen] = useState(false);
  const [pendingItems, setPendingItems] = useState<PendingItem[]>([]);
  const lastSigRef = useRef("");

  const applyRunStatus = useCallback((next: RunStatus) => {
    const sig = statusSignature(next);
    if (sig === lastSigRef.current) return;
    lastSigRef.current = sig;
    setRunStatus(next);
  }, []);

  const refreshRun = useCallback(async () => {
    if (typeof document !== "undefined" && document.hidden) return;
    try {
      applyRunStatus(await api.currentRun());
    } catch {
      // 运行记录读取失败不打扰主流程
    }
  }, [applyRunStatus]);

  const refreshPending = useCallback(
    async (overrideScanId?: string) => {
      try {
        const data = await api.syncPending(overrideScanId || scanId);
        applyRunStatus({ run: data.run, pending: data.counts });
        setPendingItems(data.items);
      } catch {
        // 清单刷新失败时保留上一次结果
      }
    },
    [applyRunStatus, scanId],
  );

  useEffect(() => {
    if (!ready) return;
    void refreshRun();
    const onVisibility = () => {
      if (!document.hidden) void refreshRun();
    };
    const timer = window.setInterval(() => void refreshRun(), 10000);
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [ready, refreshRun]);

  useEffect(() => {
    if (!ready || refreshTrigger === 0) return;
    void refreshPending(scanId);
  }, [ready, refreshTrigger, scanId, refreshPending]);

  const openPending = async () => {
    setPendingOpen(true);
    await refreshPending();
  };

  const jumpToPending = (kind: string) => {
    if (kind === "conflict" || kind.startsWith("preview")) onNavigate("templates");
    else if (kind === "unassigned" || kind === "special" || kind === "season") onNavigate("match");
    else onNavigate("scan");
    setPendingOpen(false);
  };

  if (!runStatus?.run) return null;

  return (
    <>
      <div className="ani-run-pill">
        <Tooltip title="本次运行上次停在这里，关掉页面再回来也能接着走">
          <Space size={6}>
            <Text type="secondary" style={{ fontSize: 12 }}>
              运行中
            </Text>
            <Tag color="geekblue" style={{ marginInlineEnd: 0 }}>
              {runStatus.run.stage_label}
            </Tag>
          </Space>
        </Tooltip>
        {runStatus.locked && (
          <Tag color="orange" style={{ marginInlineEnd: 0 }}>
            正在推进
          </Tag>
        )}
        <Button
          size="small"
          type="text"
          style={{ paddingInline: 6, height: 24, fontSize: 12 }}
          onClick={() => onNavigate(stagePage(runStatus.run?.stage))}
        >
          继续
        </Button>
        <Badge count={runStatus.pending.open} size="small" offset={[-2, 2]}>
          <Button
            size="small"
            type={runStatus.pending.blocking > 0 ? "primary" : "default"}
            danger={runStatus.pending.blocking > 0}
            style={{ height: 24, fontSize: 12, borderRadius: 999 }}
            onClick={() => void openPending()}
          >
            待处理
          </Button>
        </Badge>
      </div>
      <Drawer
        title={`待人工处理（${runStatus.pending.open ?? 0}）`}
        open={pendingOpen}
        onClose={() => setPendingOpen(false)}
        width={480}
      >
        {pendingItems.length === 0 ? (
          <Text type="secondary">目前没有需要你处理的事项。</Text>
        ) : (
          <Space direction="vertical" style={{ width: "100%" }} size={8}>
            {pendingItems.map((item) => (
              <div
                key={item.id}
                style={{
                  border: `1px solid ${token.colorBorderSecondary}`,
                  borderRadius: 10,
                  padding: 12,
                  background: "var(--ani-subtle)",
                }}
              >
                <Space wrap size={6}>
                  <Tag color={item.blocking ? "red" : "orange"}>{item.kind_label}</Tag>
                  <Tag color={item.blocking ? "red" : "default"}>
                    {item.blocking ? "会挡住下一步" : "不影响继续"}
                  </Tag>
                </Space>
                <div style={{ fontWeight: 600, marginTop: 6, wordBreak: "break-all" }}>
                  {item.title || item.ref_id}
                </div>
                <div style={{ color: token.colorTextSecondary, fontSize: 12, marginTop: 3 }}>
                  {item.reason}
                </div>
                <div
                  style={{
                    marginTop: 8,
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                  }}
                >
                  <Text type="secondary" style={{ fontSize: 12 }}>
                    {item.resolved_at
                      ? `${item.resolved_by || "已处理"} · ${item.resolved_at.slice(0, 19).replace("T", " ")}`
                      : "还没人处理"}
                  </Text>
                  <Button size="small" onClick={() => jumpToPending(item.kind)}>
                    去处理
                  </Button>
                </div>
              </div>
            ))}
          </Space>
        )}
      </Drawer>
    </>
  );
}
