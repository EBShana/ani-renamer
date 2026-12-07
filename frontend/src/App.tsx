import { Suspense, lazy, useCallback, useEffect, useRef, useState } from "react";
import { Layout, Menu, Modal, Segmented, Space, Spin, Tag, Typography, message, theme } from "antd";
import { EditOutlined, FolderOpenOutlined, LinkOutlined, SettingOutlined } from "@ant-design/icons";
import { api } from "./api";
import type { NamingPreset, QueueView, ScanPayload, WorkflowPreset } from "./types";
import { useTheme } from "./theme";
import ScanPage from "./pages/ScanPage";
import RunStatusBar from "./components/RunStatusBar";

const MatchPage = lazy(() => import("./pages/MatchPage"));
const TemplatePage = lazy(() => import("./pages/TemplatePage"));
const SettingsPage = lazy(() => import("./pages/SettingsPage"));
const LoginPage = lazy(() => import("./pages/LoginPage"));

const { Header, Content } = Layout;
const { Text } = Typography;

const STEPS = [
  { key: "scan", label: "扫描" },
  { key: "match", label: "匹配作品" },
  { key: "preview", label: "模板与预览" },
  { key: "done", label: "已完成" },
];

export default function App() {
  const { token } = theme.useToken();
  const { mode, setMode, resolved } = useTheme();
  const [page, setPage] = useState("scan");
  const [scan, setScan] = useState<ScanPayload | null>(null);
  const [queue, setQueue] = useState<QueueView | null>(null);
  const [namingPresets, setNamingPresets] = useState<NamingPreset[]>([]);
  const [namingPresetId, setNamingPresetId] = useState("");
  const [workflowPresets, setWorkflowPresets] = useState<WorkflowPreset[]>([]);
  const [workflowPresetId, setWorkflowPresetId] = useState("");
  // 预设应用 / 设置页保存后 +1，让已挂载的页面重新读设置
  const [settingsVersion, setSettingsVersion] = useState(0);
  const [auth, setAuth] = useState<{ enabled: boolean; authenticated: boolean } | null>(null);
  const [pendingTrigger, setPendingTrigger] = useState(0);

  // 防止旧的 queue 请求晚到覆盖新扫描，也避免 reloadQueue 闭包读到旧的 scan_id
  const scanIdRef = useRef<string | undefined>(undefined);
  const queueSeqRef = useRef(0);
  scanIdRef.current = scan?.scan_id;

  const ready = auth !== null && (!auth.enabled || auth.authenticated);

  useEffect(() => {
    api
      .authStatus()
      .then(setAuth)
      .catch(() => setAuth({ enabled: false, authenticated: true }));
    const onUnauthorized = () => setAuth({ enabled: true, authenticated: false });
    window.addEventListener("ani-unauthorized", onUnauthorized);
    return () => window.removeEventListener("ani-unauthorized", onUnauthorized);
  }, []);

  const loadQueue = useCallback(async (scanId: string) => {
    const seq = ++queueSeqRef.current;
    try {
      const next = await api.queue(scanId);
      if (seq === queueSeqRef.current) setQueue(next);
    } catch (error) {
      if (seq === queueSeqRef.current) {
        message.error(`读取清单失败：${(error as Error).message}`);
      }
    }
  }, []);

  const reloadQueue = useCallback(async () => {
    const currentId = scanIdRef.current;
    if (!currentId) return;
    await loadQueue(currentId);
  }, [loadQueue]);

  const updateScan = useCallback(
    (payload: ScanPayload | null) => {
      scanIdRef.current = payload?.scan_id;
      setScan(payload);
      if (payload) {
        void loadQueue(payload.scan_id);
        setPendingTrigger((v) => v + 1);
      } else {
        queueSeqRef.current += 1;
        setQueue(null);
      }
    },
    [loadQueue],
  );

  const loadNamingPresets = useCallback(async (selectId?: string) => {
    try {
      const response = await api.namingPresets();
      setNamingPresets(response.presets);
      setNamingPresetId((current) => {
        if (selectId) return selectId;
        if (response.presets.some((item) => item.id === current)) return current;
        const fallback = response.presets.find((item) => item.is_default) ?? response.presets[0];
        return fallback ? fallback.id : "";
      });
      return response.presets;
    } catch (error) {
      message.error(`读取命名预设失败：${(error as Error).message}`);
      return [];
    }
  }, []);

  const loadWorkflowPresets = useCallback(async (selectId?: string) => {
    try {
      const response = await api.workflowPresets();
      setWorkflowPresets(response.presets);
      setWorkflowPresetId((current) => {
        if (selectId) return selectId;
        if (response.presets.some((item) => item.id === current)) return current;
        const fallback = response.presets.find((item) => item.is_default) ?? response.presets[0];
        return fallback ? fallback.id : "";
      });
      return response.presets;
    } catch (error) {
      message.error(`读取工作流预设失败：${(error as Error).message}`);
      return [];
    }
  }, []);

  useEffect(() => {
    if (ready) {
      void loadNamingPresets();
      void loadWorkflowPresets();
    }
  }, [ready, loadNamingPresets, loadWorkflowPresets]);

  const bumpSettings = useCallback(() => setSettingsVersion((value) => value + 1), []);

  const confirmPresetSwitch = useCallback(
    async (options: {
      kind: "workflow" | "naming";
      id: string;
      applySelection: () => void;
    }) => {
      const { kind, id, applySelection } = options;
      const isWorkflow = kind === "workflow";
      try {
        const diff = isWorkflow
          ? await api.workflowPresetSettingsDiff(id)
          : await api.namingPresetSettingsDiff(id);
        if (!diff.changes.length) {
          applySelection();
          return;
        }
        const lines = diff.changes.map(
          (change) =>
            `${change.label}：${String(change.current ?? "（空）")} → ${String(change.next ?? "（空）")}`,
        );
        Modal.confirm({
          title: `切到${isWorkflow ? "工作流" : "命名"}预设「${diff.preset_name}」？`,
          content: (
            <div>
              <div>
                {isWorkflow
                  ? "这个预设是一整套工作流设置（识别、AI、执行），和你现在的设置不一样："
                  : "这个命名预设带着一套命名与目录摆放选项，和你现在的设置不一样："}
              </div>
              <div
                style={{
                  marginTop: 8,
                  maxHeight: 260,
                  overflow: "auto",
                  whiteSpace: "pre-wrap",
                  color: token.colorTextTertiary,
                }}
              >
                {lines.join("\n")}
              </div>
              <div style={{ marginTop: 8 }}>
                {isWorkflow
                  ? "「按预设设置切换」会整套替换你现在调过的值；想保留现在的设置，就选「只换名字，不改设置」。模板和命名选项不受影响，它们由命名预设管。"
                  : "模板会直接换成这个预设的模板；选「按预设设置切换」还会一并替换命名与目录摆放选项。"}
              </div>
            </div>
          ),
          okText: "按预设设置切换",
          cancelText: isWorkflow ? "只换名字，不改设置" : "只换模板，不改选项",
          onOk: async () => {
            try {
              if (isWorkflow) await api.applyWorkflowPresetSettings(id);
              else await api.applyNamingPresetSettings(id);
              applySelection();
              bumpSettings();
              message.success(`已按${isWorkflow ? "工作流" : "命名"}预设切换`);
            } catch (error) {
              message.error(`应用预设设置失败：${(error as Error).message}`);
              throw error;
            }
          },
          onCancel: applySelection,
        });
      } catch (error) {
        message.error(
          `读取${isWorkflow ? "工作流" : "命名"}预设设置失败：${(error as Error).message}`,
        );
        applySelection();
      }
    },
    [bumpSettings, token.colorTextTertiary],
  );

  const changeWorkflowPreset = useCallback(
    async (id: string) => {
      if (id === workflowPresetId) return;
      const namingId = workflowPresets.find((item) => item.id === id)?.naming_preset_id ?? "";
      await confirmPresetSwitch({
        kind: "workflow",
        id,
        applySelection: () => {
          setWorkflowPresetId(id);
          if (namingId) setNamingPresetId(namingId);
        },
      });
    },
    [workflowPresetId, workflowPresets, confirmPresetSwitch],
  );

  const changeNamingPreset = useCallback(
    async (id: string) => {
      if (id === namingPresetId) return;
      await confirmPresetSwitch({
        kind: "naming",
        id,
        applySelection: () => setNamingPresetId(id),
      });
    },
    [namingPresetId, confirmPresetSwitch],
  );

  const fallbackView = (
    <div style={{ display: "flex", justifyContent: "center", padding: "64px 0" }}>
      <Spin tip="加载中…" />
    </div>
  );

  if (auth === null) {
    return (
      <Layout style={{ minHeight: "100vh", justifyContent: "center", alignItems: "center" }}>
        <Spin size="large" />
      </Layout>
    );
  }

  if (!ready) {
    return (
      <Suspense fallback={fallbackView}>
        <LoginPage onLoggedIn={() => setAuth({ enabled: true, authenticated: true })} />
      </Suspense>
    );
  }

  return (
    <Layout style={{ minHeight: "100vh" }}>
      <Header
        style={{
          display: "flex",
          alignItems: "center",
          gap: 24,
          height: 64,
          paddingInline: 24,
          background: token.colorBgContainer,
          borderBottom: `1px solid ${token.colorBorderSecondary}`,
        }}
      >
        <div
          style={{
            color: token.colorText,
            fontWeight: 600,
            fontSize: 16,
            whiteSpace: "nowrap",
          }}
        >
          Anime Renamer
        </div>
        <Menu
          theme={resolved === "dark" ? "dark" : "light"}
          mode="horizontal"
          selectedKeys={[page]}
          onClick={(info) => setPage(info.key)}
          style={{ flex: 1, background: "transparent", minWidth: 320, borderBottom: "none" }}
          items={[
            { key: "scan", icon: <FolderOpenOutlined />, label: "扫描" },
            { key: "match", icon: <LinkOutlined />, label: "匹配作品" },
            { key: "templates", icon: <EditOutlined />, label: "模板与预览" },
            { key: "settings", icon: <SettingOutlined />, label: "设置" },
          ]}
        />
        <Segmented
          size="small"
          value={mode}
          onChange={(value) => setMode(value as "system" | "light" | "dark")}
          options={[
            { label: "跟随系统", value: "system" },
            { label: "浅色", value: "light" },
            { label: "深色", value: "dark" },
          ]}
        />
      </Header>
      <Content
        style={{
          padding: 24,
          width: "100%",
          maxWidth: 1400,
          margin: "0 auto",
          boxSizing: "border-box",
        }}
      >
        <RunStatusBar
          ready={ready}
          scanId={scan?.scan_id}
          refreshTrigger={pendingTrigger}
          onNavigate={setPage}
        />
        {scan && queue && (
          <Space wrap size={8} style={{ marginBottom: 16 }}>
            <Text type="secondary">流程：</Text>
            {STEPS.map((step) => {
              const active =
                (step.key === "preview" && page === "templates") ||
                (step.key !== "preview" && page === step.key);
              return (
                <Tag key={step.key} color={active ? "blue" : undefined}>
                  {step.label} {queue.counts[step.key as keyof typeof queue.counts] ?? 0}
                </Tag>
              );
            })}
            <Text type="secondary" style={{ fontSize: 12 }}>
              条目在页面之间是「移动」不是复制，同一文件不会重复出现或被重复执行。
            </Text>
          </Space>
        )}
        {page === "scan" && (
          <ScanPage
            scan={scan}
            queue={queue}
            onScan={updateScan}
            onNext={() => setPage("match")}
            reloadQueue={reloadQueue}
            workflowPresets={workflowPresets}
            workflowPresetId={workflowPresetId}
            onWorkflowPresetChange={changeWorkflowPreset}
            namingPresets={namingPresets}
            namingPresetId={namingPresetId}
            onNamingPresetChange={changeNamingPreset}
            reloadWorkflowPresets={loadWorkflowPresets}
            settingsVersion={settingsVersion}
            onSettingsChanged={bumpSettings}
          />
        )}
        <Suspense fallback={fallbackView}>
          {page === "match" && (
            <MatchPage
              scan={scan}
              queue={queue}
              onScanUpdate={(payload) => {
                setScan(payload);
                setPendingTrigger((v) => v + 1);
              }}
              reloadQueue={reloadQueue}
              onGoScan={() => setPage("scan")}
              onNext={() => setPage("templates")}
            />
          )}
          {page === "templates" && (
            <TemplatePage
              scan={scan}
              queue={queue}
              reloadQueue={reloadQueue}
              namingPresets={namingPresets}
              namingPresetId={namingPresetId}
              onNamingPresetChange={changeNamingPreset}
              reloadNamingPresets={loadNamingPresets}
              onPresetsImported={async () => {
                await loadWorkflowPresets();
              }}
              onGoScan={() => setPage("scan")}
              onGoMatch={() => setPage("match")}
              onGoSettings={() => setPage("settings")}
              onScan={updateScan}
              onSettingsChanged={bumpSettings}
              settingsVersion={settingsVersion}
            />
          )}
          {page === "settings" && <SettingsPage />}
        </Suspense>
      </Content>
    </Layout>
  );
}
