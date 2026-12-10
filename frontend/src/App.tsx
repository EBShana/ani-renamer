import { Suspense, lazy, useCallback, useEffect, useRef, useState } from "react";
import { Alert, Button, Layout, Modal, Segmented, Space, Spin, Tag, Tooltip, message, theme } from "antd";
import {
  CheckCircleOutlined,
  EditOutlined,
  FolderOpenOutlined,
  LinkOutlined,
  LoadingOutlined,
  SettingOutlined,
  SlidersOutlined,
  ThunderboltOutlined,
} from "@ant-design/icons";
import { api } from "./api";
import type {
  AutoMatchResult,
  NamingPreset,
  QueueView,
  ScanPayload,
  WorkflowPreset,
} from "./types";
import { useTheme } from "./theme";
import ScanPage from "./pages/ScanPage";
import RunStatusBar from "./components/RunStatusBar";

const MatchPage = lazy(() => import("./pages/MatchPage"));
const TemplatePage = lazy(() => import("./pages/TemplatePage"));
const SettingsPage = lazy(() => import("./pages/SettingsPage"));
const LoginPage = lazy(() => import("./pages/LoginPage"));

const { Content } = Layout;

const NAV_ITEMS = [
  { key: "scan", stage: "scan", icon: <FolderOpenOutlined />, label: "1. 扫描" },
  { key: "match", stage: "match", icon: <LinkOutlined />, label: "2. 匹配作品" },
  { key: "templates", stage: "preview", icon: <EditOutlined />, label: "3. 模板与预览" },
  { key: "workflow", stage: null, icon: <SlidersOutlined />, label: "工作流预设" },
  { key: "settings", stage: null, icon: <SettingOutlined />, label: "设置" },
] as const;

export default function App() {
  const { token } = theme.useToken();
  const { mode, setMode } = useTheme();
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
  const [matchRefreshVersion, setMatchRefreshVersion] = useState(0);
  const [flowAutoResults, setFlowAutoResults] = useState<Record<string, AutoMatchResult>>({});
  const [focusOperationId, setFocusOperationId] = useState<string | null>(null);
  const [autoFlow, setAutoFlow] = useState<{
    running: boolean;
    step: "scan" | "match" | "preview" | "execute" | "done" | "paused" | "error";
    pausedAt?: "scan" | "match" | "preview";
    message: string;
    detail?: string;
    readyCount?: number;
  } | null>(null);
  const autoFlowAbortRef = useRef(false);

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

  const runAutoFlow = useCallback(
    async (options: {
      fromStep: "scan" | "match" | "preview";
      groupIds?: string[];
      skipUnready?: boolean;
    }) => {
      autoFlowAbortRef.current = false;
      const isAborted = () => autoFlowAbortRef.current;
      let currentScan: ScanPayload | null = scan;

      try {
        // ---------------- 第 1 步：正常扫描并带入「2. 匹配作品」 ----------------
        if (options.fromStep === "scan") {
          const groupIds = options.groupIds ?? [];
          if (!groupIds.length) {
            message.warning("请先勾选至少一个目录组");
            return;
          }
          setFlowAutoResults({});
          setAutoFlow({
            running: true,
            step: "scan",
            message: "一键全流程（1/3）：正在扫描选中的目录组…",
          });
          const scanned = await api.scan(groupIds);
          if (isAborted()) {
            setAutoFlow(null);
            return;
          }
          currentScan = scanned;
          scanIdRef.current = scanned.scan_id;
          setScan(scanned);
          setPendingTrigger((v) => v + 1);
          const q1 = await api.queue(scanned.scan_id);
          setQueue(q1);
          if (q1.entries.length === 0) {
            setPage("scan");
            setAutoFlow({
              running: false,
              step: "paused",
              pausedAt: "scan",
              message: "一键全流程停留在「1. 扫描」",
              detail: "选中的目录组里没有扫描到可处理的文件。",
            });
            return;
          }
          const scanIds = q1.entries
            .filter((entry) => entry.stage === "scan")
            .map((entry) => entry.entry_id);
          if (scanIds.length > 0) {
            const q2 = await api.queueMove(scanned.scan_id, scanIds, "match");
            setQueue(q2);
          }
          setPage("match");
        }

        if (!currentScan) {
          setPage("scan");
          setAutoFlow({
            running: false,
            step: "paused",
            pausedAt: "scan",
            message: "还没有扫描结果，请先在「1. 扫描」勾选目录组",
          });
          return;
        }

        // ---------------- 第 2 步：自动匹配 TMDB + 自动分季 ----------------
        if (options.fromStep === "scan" || options.fromStep === "match") {
          if (isAborted()) {
            setAutoFlow(null);
            return;
          }
          setPage("match");
          setAutoFlow({
            running: true,
            step: "match",
            message: "一键全流程（2/3）：正在自动匹配 TMDB 与识别多季…",
          });

          const preGroups = await api.matchGroups(currentScan.scan_id);
          if (!options.skipUnready && preGroups.groups.some((g) => !g.match)) {
            try {
              const autoRes = await api.matchAuto({
                scan_id: currentScan.scan_id,
                limit: 200,
              });
              if (autoRes.results?.length) {
                setFlowAutoResults((prev) => ({
                  ...prev,
                  ...Object.fromEntries(autoRes.results.map((item) => [item.group_id, item])),
                }));
              }
            } catch (error) {
              setMatchRefreshVersion((v) => v + 1);
              setAutoFlow({
                running: false,
                step: "paused",
                pausedAt: "match",
                message: "一键全流程停留在「2. 匹配作品」",
                detail: `自动匹配无法继续：${(error as Error).message}`,
              });
              return;
            }
          }

          if (isAborted()) {
            setAutoFlow(null);
            return;
          }

          const [freshScan, latestGroupsRes, latestOverview, initialQueue] = await Promise.all([
            api.getScan(currentScan.scan_id),
            api.matchGroups(currentScan.scan_id),
            api.identify(currentScan.scan_id),
            api.queue(currentScan.scan_id),
          ]);
          currentScan = freshScan;
          setScan(freshScan);
          let latestQueue = initialQueue;
          setQueue(latestQueue);

          // 结构唯一归属的特典目录（例如作品夹下唯一的 SPs/CDs/EXTRA）顺手自动确认，避免阻塞后续推进
          const readyWorkIdsForSpecial = new Set(
            latestGroupsRes.groups
              .filter((g) => g.match && !g.mixed_match && !g.season_pending)
              .map((g) => g.group_id),
          );
          let specialConfirmed = false;
          for (const dir of latestOverview.special_suggestions ?? []) {
            if (dir.confirmed || dir.candidates.length !== 1) continue;
            const ownerId = dir.candidates[0]?.work_id;
            if (ownerId && readyWorkIdsForSpecial.has(ownerId)) {
              try {
                await api.identifySpecial({
                  scan_id: currentScan.scan_id,
                  folder_key: dir.folder_key,
                  action: "assign",
                  work_id: ownerId,
                });
                specialConfirmed = true;
              } catch {
                // 单个特典确认失败不阻塞主流程
              }
            }
          }
          if (specialConfirmed) {
            currentScan = await api.getScan(currentScan.scan_id);
            setScan(currentScan);
            latestQueue = await api.queue(currentScan.scan_id);
            setQueue(latestQueue);
          }

          setMatchRefreshVersion((v) => v + 1);
          setPendingTrigger((v) => v + 1);

          const unassignedCount =
            (latestOverview.summary.suspected ?? 0) + (latestOverview.summary.unassigned ?? 0);
          const unresolvedCollections = (latestOverview.collections ?? []).filter(
            (item) => !item.decision,
          );
          const unresolvedCollectionFiles = new Set(
            unresolvedCollections.map((item) => item.file_id),
          );
          const matchEntries = latestQueue.entries.filter((entry) => entry.stage === "match");
          const workIdsInMatch = new Set(
            matchEntries.map((entry) => entry.work_id).filter(Boolean) as string[],
          );
          const matchGroups = latestGroupsRes.groups.filter((g) =>
            workIdsInMatch.has(g.group_id),
          );
          const unmatchedGroups = matchGroups.filter((g) => !g.match || g.mixed_match);
          const pendingSeasonGroups = matchGroups.filter((g) => g.match && g.season_pending);
          const readyGroups = matchGroups.filter(
            (g) => g.match && !g.mixed_match && !g.season_pending,
          );

          const blockerParts: string[] = [];
          if (unassignedCount > 0) blockerParts.push(`未归属 ${unassignedCount} 项`);
          if (unmatchedGroups.length > 0) blockerParts.push(`待手动匹配 ${unmatchedGroups.length} 部`);
          if (pendingSeasonGroups.length > 0)
            blockerParts.push(`待确认季号 ${pendingSeasonGroups.length} 部`);
          if (unresolvedCollections.length > 0)
            blockerParts.push(`待选择合集 ${unresolvedCollections.length} 个`);

          if (blockerParts.length > 0 && !options.skipUnready) {
            setAutoFlow({
              running: false,
              step: "paused",
              pausedAt: "match",
              readyCount: readyGroups.length,
              message: `一键全流程停留在「2. 匹配作品」（已自动匹配 ${readyGroups.length} 部）`,
              detail: `以下项目需要你先确认：${blockerParts.join("、")}。处理完后可点「继续一键全流程」，或直接把已匹配的 ${readyGroups.length} 部推进到改名。`,
            });
            return;
          }

          const readyGroupIdSet = new Set(readyGroups.map((g) => g.group_id));
          const toPreviewIds = options.skipUnready
            ? matchEntries
                .filter(
                  (entry) =>
                    Boolean(entry.work_id) &&
                    readyGroupIdSet.has(String(entry.work_id)) &&
                    !entry.file_ids.some((fid) => unresolvedCollectionFiles.has(fid)),
                )
                .map((entry) => entry.entry_id)
            : matchEntries.map((entry) => entry.entry_id);

          if (toPreviewIds.length > 0) {
            const q3 = await api.queueMove(currentScan.scan_id, toPreviewIds, "preview");
            setQueue(q3);
          } else if (!latestQueue.entries.some((entry) => entry.stage === "preview")) {
            setAutoFlow({
              running: false,
              step: "paused",
              pausedAt: "match",
              readyCount: 0,
              message: "一键全流程停留在「2. 匹配作品」",
              detail: "目前没有可以推进到预览页的作品，请先在下方处理未归属或匹配项。",
            });
            return;
          }
          setPage("templates");
        }

        // ---------------- 第 3 步：预览校验并启动执行 + 刮削 ----------------
        if (isAborted()) {
          setAutoFlow(null);
          return;
        }
        setPage("templates");
        setAutoFlow({
          running: true,
          step: "preview",
          message: "一键全流程（3/3）：正在生成命名预览并检查冲突…",
        });

        const qPreview = await api.queue(currentScan.scan_id);
        setQueue(qPreview);
        const previewEntries = qPreview.entries.filter((entry) => entry.stage === "preview");
        if (previewEntries.length === 0) {
          setAutoFlow({
            running: false,
            step: "paused",
            pausedAt: "preview",
            message: "一键全流程停留在「3. 模板与预览」",
            detail: "预览页里没有待处理的条目。",
          });
          return;
        }

        const activePresetId =
          namingPresetId ||
          namingPresets.find((p) => p.is_default)?.id ||
          namingPresets[0]?.id ||
          "";
        const fileIds = previewEntries.flatMap((entry) => (entry.is_folder ? [] : entry.file_ids));
        const folderIds = previewEntries
          .filter((entry) => entry.is_folder)
          .map((entry) => entry.folder_key || "")
          .filter(Boolean);

        const prev = await api.preview({
          scan_id: currentScan.scan_id,
          naming_preset_id: activePresetId || undefined,
          file_ids: fileIds,
          folder_ids: folderIds,
        });

        const unresolvedDups = (prev.duplicates ?? []).filter((dup) => !dup.decision);
        const errorRows = (prev.rows ?? []).filter((row) => row.status === "error");
        if (unresolvedDups.length > 0 || errorRows.length > 0) {
          const parts: string[] = [];
          if (unresolvedDups.length > 0) parts.push(`${unresolvedDups.length} 组重复集`);
          if (errorRows.length > 0) parts.push(`${errorRows.length} 条报错/冲突`);
          setAutoFlow({
            running: false,
            step: "paused",
            pausedAt: "preview",
            message: "一键全流程停留在「3. 模板与预览」",
            detail: `预览检查发现 ${parts.join("、")}，请先在下方处理后点「继续一键全流程」或直接点「执行」。`,
          });
          return;
        }

        const actionable = (prev.rows ?? []).filter(
          (row) => row.action === "rename" && row.status !== "error",
        );
        if (actionable.length === 0) {
          setAutoFlow({
            running: false,
            step: "paused",
            pausedAt: "preview",
            message: "一键全流程停留在「3. 模板与预览」",
            detail: "当前预览里没有需要改名或移动的文件（可能全部已在目标位置或按设置跳过）。",
          });
          return;
        }

        if (isAborted()) {
          setAutoFlow(null);
          return;
        }

        await api
          .saveSelection(
            currentScan.scan_id,
            "preview",
            previewEntries.map((entry) => entry.entry_id),
          )
          .catch(() => undefined);

        setAutoFlow({
          running: true,
          step: "execute",
          message: `一键全流程（3/3）：正在启动文件整理与刮削（共 ${actionable.length} 个文件）…`,
        });

        const execRes = await api.execute({
          scan_id: currentScan.scan_id,
          naming_preset_id: activePresetId || undefined,
          file_ids: fileIds,
          folder_ids: folderIds,
          confirm_risks: true,
        });

        if (execRes.operation_id) {
          setFocusOperationId(execRes.operation_id);
          setAutoFlow({
            running: false,
            step: "done",
            message: `一键全流程已进入执行阶段（共 ${execRes.total ?? actionable.length} 个文件）`,
            detail: "下方「执行进度」正在实时展示文件整理与本地刮削进度；如遇到目标已存在冲突会自动弹窗提示。",
          });
        } else {
          setAutoFlow({
            running: false,
            step: "paused",
            pausedAt: "preview",
            message: "一键全流程停留在「3. 模板与预览」",
            detail: execRes.message || "没有可执行的文件。",
          });
        }
      } catch (error) {
        setAutoFlow({
          running: false,
          step: "error",
          message: "一键全流程中断",
          detail: (error as Error).message,
        });
      }
    },
    [scan, namingPresetId, namingPresets],
  );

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
    <div style={{ display: "flex", justifyContent: "center", padding: "72px 0" }}>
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
      <header className="ani-header">
        <div className="ani-brand">
          <span className="ani-brand-mark" aria-hidden>
            A
          </span>
          <span>Anime Renamer</span>
        </div>

        <nav className="ani-nav" aria-label="主导航">
          {NAV_ITEMS.map((item) => {
            const count =
              scan && queue && item.stage
                ? queue.counts[item.stage as keyof typeof queue.counts] ?? 0
                : null;
            return (
              <button
                key={item.key}
                type="button"
                className={`ani-nav-btn${page === item.key ? " is-active" : ""}`}
                onClick={() => setPage(item.key)}
              >
                {item.icon}
                <span>{item.label}</span>
                {count !== null && <span className="ani-nav-count">{count}</span>}
              </button>
            );
          })}
        </nav>

        {scan && queue && queue.counts.done > 0 && (
          <Tooltip title="条目在页面之间是「移动」不是复制，已完成条目不会重复执行">
            <Tag color="success" icon={<CheckCircleOutlined />} style={{ marginInlineEnd: 0 }}>
              已完成 {queue.counts.done}
            </Tag>
          </Tooltip>
        )}

        <div className="ani-header-spacer" />

        <RunStatusBar
          ready={ready}
          scanId={scan?.scan_id}
          refreshTrigger={pendingTrigger}
          onNavigate={setPage}
        />

        <Segmented
          size="small"
          value={mode}
          onChange={(value) => setMode(value as "system" | "light" | "dark")}
          options={[
            { label: "自动", value: "system" },
            { label: "浅色", value: "light" },
            { label: "深色", value: "dark" },
          ]}
        />
      </header>

      <Content className="ani-content">
        {autoFlow && (
          <Alert
            style={{ marginBottom: 12 }}
            showIcon
            icon={autoFlow.running ? <LoadingOutlined /> : <ThunderboltOutlined />}
            type={
              autoFlow.step === "error"
                ? "error"
                : autoFlow.step === "paused"
                  ? "warning"
                  : autoFlow.step === "done"
                    ? "success"
                    : "info"
            }
            message={autoFlow.message}
            description={autoFlow.detail}
            action={
              <Space wrap size={6}>
                {autoFlow.running ? (
                  <Button
                    size="small"
                    danger
                    onClick={() => {
                      autoFlowAbortRef.current = true;
                      setAutoFlow(null);
                    }}
                  >
                    中止
                  </Button>
                ) : (
                  <>
                    {autoFlow.pausedAt && autoFlow.pausedAt !== "scan" && (
                      <Button
                        size="small"
                        type="primary"
                        onClick={() =>
                          void runAutoFlow({ fromStep: autoFlow.pausedAt as "match" | "preview" })
                        }
                      >
                        继续一键全流程
                      </Button>
                    )}
                    {autoFlow.pausedAt === "match" && (autoFlow.readyCount ?? 0) > 0 && (
                      <Button
                        size="small"
                        onClick={() =>
                          void runAutoFlow({ fromStep: "match", skipUnready: true })
                        }
                      >
                        跳过未就绪，先执行已匹配的 {autoFlow.readyCount} 部
                      </Button>
                    )}
                    <Button size="small" onClick={() => setAutoFlow(null)}>
                      关闭
                    </Button>
                  </>
                )}
              </Space>
            }
          />
        )}
        {page === "scan" && (
          <ScanPage
            scan={scan}
            queue={queue}
            onScan={updateScan}
            onNext={() => setPage("match")}
            onStartAutoFlow={(groupIds) => void runAutoFlow({ fromStep: "scan", groupIds })}
            autoFlowRunning={Boolean(autoFlow?.running)}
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
              externalRefreshVersion={matchRefreshVersion}
              externalAutoResults={flowAutoResults}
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
              focusOperationId={focusOperationId}
              onFocusOperationHandled={() => setFocusOperationId(null)}
            />
          )}
          {page === "workflow" && (
            <SettingsPage
              key="workflow"
              section="workflow"
              workflowPresets={workflowPresets}
              workflowPresetId={workflowPresetId}
              onWorkflowPresetChange={changeWorkflowPreset}
              reloadWorkflowPresets={loadWorkflowPresets}
              namingPresets={namingPresets}
              settingsVersion={settingsVersion}
              onSettingsChanged={bumpSettings}
            />
          )}
          {page === "settings" && (
            <SettingsPage
              key="settings"
              section="settings"
              settingsVersion={settingsVersion}
              onSettingsChanged={bumpSettings}
            />
          )}
        </Suspense>
      </Content>
    </Layout>
  );
}
