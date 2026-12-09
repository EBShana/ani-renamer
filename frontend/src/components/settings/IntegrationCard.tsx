import { useEffect, useState } from "react";
import {
  Alert,
  Button,
  Card,
  Collapse,
  Empty,
  Input,
  Popconfirm,
  Select,
  Space,
  Table,
  Tag,
  Typography,
  message,
} from "antd";
import {
  CopyOutlined,
  EyeInvisibleOutlined,
  EyeOutlined,
  KeyOutlined,
  ReloadOutlined,
  SlidersOutlined,
} from "@ant-design/icons";
import type { ColumnsType } from "antd/es/table";
import { api } from "../../api";
import type {
  IntegrationApiKeyStatus,
  IntegrationConfig,
  IntegrationJob,
} from "../../types";

const { Text } = Typography;

const JOB_STATUS_META: Record<string, { color: string; label: string }> = {
  done: { color: "green", label: "已完成" },
  dry_run: { color: "cyan", label: "演练预览" },
  running: { color: "processing", label: "处理中" },
  conflict: { color: "orange", label: "存在冲突" },
  needs_attention: { color: "gold", label: "需人工处理" },
  partial: { color: "orange", label: "部分完成" },
  failed: { color: "red", label: "失败" },
};

const formatTime = (value?: string) => {
  if (!value) return "—";
  return new Date(value).toLocaleString("zh-CN", { hour12: false });
};

/** 外部联动配置（API Key 管理、调用示例、联动任务历史）。 */
export default function IntegrationCard() {
  const [keyState, setKeyState] = useState<IntegrationApiKeyStatus | null>(null);
  const [reveal, setReveal] = useState(false);
  const [busyKey, setBusyKey] = useState(false);
  const [integConfig, setIntegConfig] = useState<IntegrationConfig | null>(null);
  const [savingConfig, setSavingConfig] = useState(false);
  const [jobs, setJobs] = useState<IntegrationJob[]>([]);
  const [loadingJobs, setLoadingJobs] = useState(false);

  const loadAll = async () => {
    setLoadingJobs(true);
    try {
      const [keyResp, configResp, jobsResp] = await Promise.all([
        api.integrationApiKey(),
        api.integrationConfig(),
        api.integrationJobs(20),
      ]);
      setKeyState(keyResp);
      setIntegConfig(configResp);
      setJobs(jobsResp.jobs ?? []);
    } catch {
      // 忽略首次加载异常
    } finally {
      setLoadingJobs(false);
    }
  };

  const handleWorkflowPresetChange = async (nextId: string) => {
    setSavingConfig(true);
    try {
      const res = await api.updateIntegrationConfig(nextId);
      setIntegConfig((prev) => ({
        workflow_presets: prev?.workflow_presets ?? [],
        default_workflow_preset_id: res.default_workflow_preset_id,
        default_workflow_preset_name: res.default_workflow_preset_name,
      }));
      message.success(
        res.default_workflow_preset_id
          ? `外部任务默认工作流预设已设为「${res.default_workflow_preset_name}」`
          : "已恢复为跟随当前全局设置",
      );
    } catch (error) {
      message.error(`保存失败：${(error as Error).message}`);
    } finally {
      setSavingConfig(false);
    }
  };

  useEffect(() => {
    void loadAll();
  }, []);

  const rotateKey = async () => {
    setBusyKey(true);
    try {
      const next = await api.rotateIntegrationApiKey();
      setKeyState(next);
      setReveal(true);
      message.success("已生成新的外部联动 API Key");
    } catch (error) {
      message.error(`生成失败：${(error as Error).message}`);
    } finally {
      setBusyKey(false);
    }
  };

  const clearKey = async () => {
    setBusyKey(true);
    try {
      const next = await api.deleteIntegrationApiKey();
      setKeyState(next);
      setReveal(false);
      message.success("已清除外部联动 API Key");
    } catch (error) {
      message.error(`清除失败：${(error as Error).message}`);
    } finally {
      setBusyKey(false);
    }
  };

  const copyKey = async () => {
    if (!keyState?.api_key) return;
    try {
      await navigator.clipboard.writeText(keyState.api_key);
      message.success("API Key 已复制到剪贴板");
    } catch {
      message.warning("浏览器禁止自动复制，请展开后手动复制");
    }
  };

  const endpoint = `${window.location.origin}/api/integration/ingest`;
  const curlExample = `curl -X POST "${endpoint}" \\
  -H "Content-Type: application/json" \\
  -H "X-API-Key: ${keyState?.enabled ? keyState.masked : "<你的 API Key>"}" \\
  -d '{
    "path": "/media/downloads/葬送的芙莉莲",
    "id_type": "tmdb",
    "work_id": 209867,
    "media_type": "tv",
    "workflow_preset_id": "",
    "transfer_mode": "hardlink",
    "scrape": true,
    "async_mode": false,
    "webhook_url": ""
  }'`;

  const columns: ColumnsType<IntegrationJob> = [
    {
      title: "时间",
      dataIndex: "created_at",
      width: 168,
      render: (value: string) => <Text style={{ fontSize: 12 }}>{formatTime(value)}</Text>,
    },
    {
      title: "作品 / 路径",
      render: (_, record) => (
        <div>
          <div style={{ fontWeight: 500 }}>
            {record.work_title || "未命名"}{" "}
            <Text type="secondary" style={{ fontSize: 12 }}>
              {record.tmdb_id ? `TMDB:${record.tmdb_id}` : ""}
              {record.tmdb_id && record.bangumi_id ? " / " : ""}
              {record.bangumi_id ? `BGM:${record.bangumi_id}` : ""}
            </Text>
          </div>
          <Text type="secondary" className="mono" style={{ fontSize: 11 }}>
            {record.source_path}
          </Text>
        </div>
      ),
    },
    {
      title: "方式",
      width: 110,
      render: (_, record) => (
        <Space size={4} wrap>
          <Tag color={record.transfer_mode === "hardlink" ? "cyan" : "blue"} style={{ marginInlineEnd: 0 }}>
            {record.transfer_mode === "hardlink" ? "硬链接" : "移动"}
          </Tag>
          {record.scrape && (
            <Tag color="purple" style={{ marginInlineEnd: 0 }}>
              刮削
            </Tag>
          )}
        </Space>
      ),
    },
    {
      title: "状态",
      dataIndex: "status",
      width: 100,
      render: (value: string) => {
        const meta = JOB_STATUS_META[value] ?? { color: "default", label: value };
        return <Tag color={meta.color}>{meta.label}</Tag>;
      },
    },
    {
      title: "结果",
      render: (_, record) => {
        const c = record.summary?.counts;
        const s = record.summary?.scrape;
        return (
          <Space direction="vertical" size={0}>
            <Text style={{ fontSize: 12 }}>{record.message || "-"}</Text>
            {c && (
              <Text type="secondary" style={{ fontSize: 11 }}>
                成功 {c.done ?? 0} · 跳过 {c.skipped ?? 0} · 冲突 {c.conflict ?? 0} · 失败 {c.failed ?? 0}
                {s ? ` · NFO ${s.nfo_written ?? 0} · 图 ${s.images_downloaded ?? 0}` : ""}
              </Text>
            )}
          </Space>
        );
      },
    },
  ];

  return (
    <Card
      id="sec-integration"
      data-section
      title="外部联动与 API Key（Radarr / 内容库工具对接）"
      extra={
        <Button
          size="small"
          icon={<ReloadOutlined />}
          loading={loadingJobs}
          onClick={() => void loadAll()}
        >
          刷新记录
        </Button>
      }
    >
      <Space direction="vertical" size={12} style={{ width: "100%" }}>
        <Alert
          type="info"
          showIcon
          message="供外部下载/内容库管理工具在下载完成后自动调用"
          description="传入「下载目录或文件路径 + 作品 ID（同时支持 TMDB ID 和 Bangumi ID）」，本软件自动定向扫描、绑定作品信息、执行硬链接或移动入库并完成本地刮削；所有操作都会记入执行历史并支持一键撤销。"
        />

        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: 10,
            flexWrap: "wrap",
          }}
        >
          <Space wrap align="center">
            <KeyOutlined />
            <Text strong>联动 API Key</Text>
            <Tag color={keyState?.enabled ? "green" : "default"}>
              {keyState?.enabled ? "已启用" : "未设置"}
            </Tag>
            {keyState?.enabled && (
              <Input
                readOnly
                size="small"
                className="mono"
                style={{ width: 290 }}
                value={reveal ? keyState.api_key : keyState.masked}
              />
            )}
          </Space>
          <Space wrap size={6}>
            {keyState?.enabled && (
              <>
                <Button
                  size="small"
                  icon={reveal ? <EyeInvisibleOutlined /> : <EyeOutlined />}
                  onClick={() => setReveal((prev) => !prev)}
                >
                  {reveal ? "隐藏" : "显示"}
                </Button>
                <Button size="small" icon={<CopyOutlined />} onClick={() => void copyKey()}>
                  复制
                </Button>
              </>
            )}
            <Button
              size="small"
              type={keyState?.enabled ? "default" : "primary"}
              loading={busyKey}
              onClick={() => void rotateKey()}
            >
              {keyState?.enabled ? "重新生成" : "生成 API Key"}
            </Button>
            {keyState?.enabled && (
              <Popconfirm
                title="关闭外部联动 API Key？"
                description="关闭后已配置该密钥的外部工具无需密钥即可调用（开启访问密码时除外）。"
                onConfirm={() => void clearKey()}
              >
                <Button size="small" danger loading={busyKey}>
                  清除
                </Button>
              </Popconfirm>
            )}
          </Space>
        </div>

        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: 10,
            flexWrap: "wrap",
            padding: "8px 12px",
            borderRadius: 8,
            background: "var(--ani-subtle-bg)",
            border: "1px solid var(--ani-border)",
          }}
        >
          <Space direction="vertical" size={2}>
            <Space size={6} align="center">
              <SlidersOutlined />
              <Text strong>外部任务默认工作流预设</Text>
              <Tag color={integConfig?.default_workflow_preset_id ? "blue" : "default"}>
                {integConfig?.default_workflow_preset_id ? "独立预设" : "跟随全局"}
              </Tag>
            </Space>
            <Text type="secondary" style={{ fontSize: 12 }}>
              为外部软件传入的入库任务单独指定一套工作流预设（自动带出其关联命名预设、刮削、限速等选项），不影响网页端手动整理配置；外部请求里显式传的参数优先级更高。
            </Text>
          </Space>
          <Select
            size="small"
            style={{ minWidth: 260 }}
            loading={savingConfig}
            value={integConfig?.default_workflow_preset_id ?? ""}
            onChange={(value) => void handleWorkflowPresetChange(value)}
            options={[
              { value: "", label: "跟随当前全局设置（默认）" },
              ...(integConfig?.workflow_presets ?? []).map((item) => ({
                value: item.id,
                label: `${item.name}（${item.transfer_mode === "hardlink" ? "硬链接" : "移动"}${item.scraper_enabled ? " · 刮削" : ""}）`,
              })),
            ]}
          />
        </div>

        <Collapse
          ghost
          size="small"
          items={[
            {
              key: "example",
              label: <Text type="secondary">查看接口参数与调用示例（POST /api/integration/ingest）</Text>,
              children: (
                <Space direction="vertical" size={8} style={{ width: "100%" }}>
                  <Text type="secondary" style={{ fontSize: 12 }}>
                    支持参数：<code>path</code>（必填，下载文件或目录）、<code>id_type</code>（<code>tmdb</code> /{" "}
                    <code>bangumi</code>）+ <code>work_id</code>，也可同时传 <code>tmdb_id</code> 和{" "}
                    <code>bangumi_id</code>；可选 <code>media_type</code>（<code>tv</code>/<code>movie</code>）、
                    <code>season</code>（强制指定季号）、<code>workflow_preset_id</code>（单独指定本次任务的工作流预设）、
                    <code>naming_preset_id</code>（覆盖命名预设）、<code>transfer_mode</code>（<code>hardlink</code>/
                    <code>move</code>）、<code>scrape</code>（<code>true</code>/<code>false</code>）、
                    <code>async_mode</code>（大合集后台异步排队）、<code>webhook_url</code>（完成后自动 POST 回调通知）、
                    <code>target_dir</code>、<code>dry_run</code>。
                  </Text>
                  <pre
                    className="mono"
                    style={{
                      margin: 0,
                      padding: 10,
                      borderRadius: 8,
                      fontSize: 12,
                      overflowX: "auto",
                      background: "var(--ani-subtle-bg)",
                      border: "1px solid var(--ani-border)",
                    }}
                  >
                    {curlExample}
                  </pre>
                </Space>
              ),
            },
          ]}
        />

        {jobs.length === 0 ? (
          <Empty
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            description="还没有外部联动记录"
            style={{ margin: "12px 0" }}
          />
        ) : (
          <Table<IntegrationJob>
            rowKey="id"
            size="small"
            loading={loadingJobs}
            pagination={{ pageSize: 8, hideOnSinglePage: true }}
            dataSource={jobs}
            columns={columns}
          />
        )}
      </Space>
    </Card>
  );
}
