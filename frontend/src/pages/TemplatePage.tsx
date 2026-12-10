import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Alert,
  Button,
  Card,
  Checkbox,
  Col,
  Collapse,
  Empty,
  Input,
  Modal,
  Progress,
  Row,
  Segmented,
  Select,
  Space,
  Table,
  Tag,
  Tooltip,
  Tree,
  Typography,
  message,
} from "antd";
import {
  CopyOutlined,
  DeleteOutlined,
  DownloadOutlined,
  FileOutlined,
  FolderOutlined,
  PauseCircleOutlined,
  SafetyCertificateOutlined,
  SaveOutlined,
  StarOutlined,
  UploadOutlined,
} from "@ant-design/icons";
import type { ColumnsType } from "antd/es/table";
import type { DataNode } from "antd/es/tree";
import { api } from "../api";
import PageSections from "../components/SectionNav";
import AutoExecuteModal from "../components/template/AutoExecuteModal";
import ConflictModal, { statsText } from "../components/template/ConflictModal";
import DuplicatesCard from "../components/template/DuplicatesCard";
import NamingOptionsPanel from "../components/template/NamingOptionsPanel";
import type {
  DuplicateGroup,
  ExecuteRow,
  FieldPayload,
  Kind,
  OperationProgress,
  NamingPreset,
  OperationRecord,
  ParsedFile,
  PreviewResponse,
  PreviewRow,
  QueueEntry,
  QueueView,
  ScanPayload,
  TemplateSpec,
} from "../types";
import { CATEGORY_LABELS } from "../types";
import ListFilterBar, { EMPTY_FILTER, entryMatches, type ListFilterValue } from "../listFilters";

const { Text } = Typography;

const DECISION_SOURCE_LABELS: Record<string, string> = {
  human: "人工确认",
  rule: "规则自动",
  ai: "AI 决策（预留）",
  "": "未知",
};

const OPERATION_STATUS_TAGS: Record<string, { color: string; label: string }> = {
  queued: { color: "blue", label: "排队中" },
  running: { color: "processing", label: "执行中" },
  paused: { color: "gold", label: "已暂停" },
  interrupted: { color: "orange", label: "已中断" },
  cancelled: { color: "default", label: "已取消" },
  conflict: { color: "volcano", label: "待处理冲突" },
  done: { color: "green", label: "已完成" },
  partial: { color: "orange", label: "部分完成" },
  undone: { color: "default", label: "已撤销" },
};

const ACTIVE_STATUSES = ["queued", "running", "paused"];

const historyColumns = (
  busy: string,
  onUndo: (id: string) => void,
  onResume: (id: string) => void,
  onPause: (id: string) => void,
  onContinue: (id: string) => void,
  onCancel: (id: string) => void,
  onResolve: (id: string) => void,
  onScrape: (id: string) => void,
): ColumnsType<OperationRecord> => [
  {
    title: "时间",
    dataIndex: "created_at",
    width: 180,
    render: (value: string) => new Date(value).toLocaleString("zh-CN", { hour12: false }),
  },
  {
    title: "类型",
    dataIndex: "kind",
    width: 118,
    render: (value: string, record) => (
      <Space size={4} wrap>
        {value === "undo" ? <Tag>撤销</Tag> : <Tag color="blue">执行</Tag>}
        {record.summary?.transfer_mode === "hardlink" && <Tag color="cyan">硬链接</Tag>}
      </Space>
    ),
  },
  {
    title: "预设",
    dataIndex: "preset_name",
    width: 160,
    render: (value: string) => value || "-",
  },
  {
    title: "结果",
    dataIndex: "summary",
    render: (value: OperationRecord["summary"]) => (
      <Space size={6} wrap>
        <span>
          {`成功 ${value.done ?? 0} · 跳过 ${value.skipped ?? 0} · 失败 ${value.failed ?? 0} · 冲突 ${
            value.conflict ?? 0
          }`}
        </span>
        {value.scrape && (
          <Tag color={value.scrape.failed > 0 ? "orange" : "purple"} style={{ marginInlineEnd: 0 }}>
            {`刮削 NFO ${value.scrape.nfo_written} · 图 ${value.scrape.images_downloaded}`}
          </Tag>
        )}
      </Space>
    ),
  },
  {
    title: "状态",
    dataIndex: "status",
    width: 108,
    render: (value: string) => {
      const meta = OPERATION_STATUS_TAGS[value] ?? OPERATION_STATUS_TAGS.done;
      return <Tag color={meta.color}>{meta.label}</Tag>;
    },
  },
  {
    title: "决策来源",
    dataIndex: "decision_counts",
    width: 170,
    render: (value: OperationRecord["decision_counts"]) => {
      const data = value || { human: 0, rule: 0, ai: 0, unknown: 0 };
      return (
        <Space size={2} wrap>
          {data.human > 0 && <Tag color="blue">人工 {data.human}</Tag>}
          {data.rule > 0 && <Tag>规则 {data.rule}</Tag>}
          {data.ai > 0 && <Tag color="purple">AI {data.ai}</Tag>}
          {data.unknown > 0 && <Tag>未知 {data.unknown}</Tag>}
          {!data.human && !data.rule && !data.ai && !data.unknown && (
            <Text type="secondary">-</Text>
          )}
        </Space>
      );
    },
  },
  {
    title: "操作",
    dataIndex: "id",
    width: 210,
    render: (value: string, record) => {
      if (record.kind !== "execute") return <Text type="secondary">-</Text>;
      const status = record.status;
      const running = status === "running";
      const queued = status === "queued";
      const paused = status === "paused";
      const conflict = status === "conflict";
      const resumable = status === "interrupted" || status === "partial";
      const undoable =
        status === "done" || status === "partial" || status === "conflict" ||
        status === "cancelled" || status === "interrupted";
      return (
        <Space size={4} wrap>
          {running && (
            <Button size="small" icon={<PauseCircleOutlined />} loading={busy === value} onClick={() => onPause(value)}>
              暂停
            </Button>
          )}
          {queued && (
            <Button size="small" loading={busy === value} onClick={() => onCancel(value)}>
              取消
            </Button>
          )}
          {paused && (
            <Button size="small" loading={busy === value} onClick={() => onContinue(value)}>
              继续
            </Button>
          )}
          {(running || paused) && (
            <Button size="small" danger loading={busy === value} onClick={() => onCancel(value)}>
              取消
            </Button>
          )}
          {conflict && (
            <Button
              size="small"
              type="primary"
              loading={busy === value}
              onClick={() => onResolve(value)}
            >
              处理冲突
            </Button>
          )}
          {resumable && (
            <Button size="small" loading={busy === value} onClick={() => onResume(value)}>
              续跑
            </Button>
          )}
          {undoable && (
            <Button size="small" loading={busy === value} onClick={() => onScrape(value)}>
              刮削
            </Button>
          )}
          {undoable && (
            <Button size="small" loading={busy === value} onClick={() => onUndo(value)}>
              撤销
            </Button>
          )}
          {!running && !queued && !paused && !resumable && !undoable && (
            <Text type="secondary">-</Text>
          )}
        </Space>
      );
    },
  },
];


type EditorTab = Kind | "show_folder" | "season_folder";

const EDITOR_TABS: { key: EditorTab; label: string }[] = [
  { key: "episode", label: "剧集" },
  { key: "special", label: "特典" },
  { key: "movie", label: "剧场版" },
  { key: "show_folder", label: "作品根目录" },
  { key: "season_folder", label: "季文件夹" },
];

const DEFAULT_SHOW_FOLDER_TPL = "{series} ({year})";
const DEFAULT_SEASON_FOLDER_TPL = "Season {season:02}";

const STATUS_TAGS: Record<string, { color: string; label: string }> = {
  ok: { color: "green", label: "可执行" },
  warning: { color: "orange", label: "需注意" },
  error: { color: "red", label: "冲突" },
  skip: { color: "default", label: "跳过" },
};

function basename(path: string): string {
  const parts = path.split(/[\\/]/);
  return parts[parts.length - 1] || path;
}

interface Props {
  scan: ScanPayload | null;
  queue: QueueView | null;
  reloadQueue: () => Promise<void>;
  namingPresets: NamingPreset[];
  namingPresetId: string;
  onNamingPresetChange: (id: string) => void;
  reloadNamingPresets: (selectId?: string) => Promise<NamingPreset[]>;
  onPresetsImported: () => Promise<void>;
  onGoScan: () => void;
  onGoMatch: () => void;
  onGoSettings: () => void;
  onScan: (payload: ScanPayload) => void;
  onSettingsChanged: () => void;
  settingsVersion: number;
  focusOperationId?: string | null;
  onFocusOperationHandled?: () => void;
}

export default function TemplatePage({
  scan,
  queue,
  reloadQueue,
  namingPresets,
  namingPresetId,
  onNamingPresetChange,
  reloadNamingPresets,
  onPresetsImported,
  onGoScan,
  onGoMatch,
  onGoSettings,
  onScan,
  onSettingsChanged,
  settingsVersion,
  focusOperationId,
  onFocusOperationHandled,
}: Props) {
  const [checkedEntries, setCheckedEntries] = useState<string[]>([]);
  const [filters, setFilters] = useState<ListFilterValue>(EMPTY_FILTER);
  const [draft, setDraft] = useState<NamingPreset | null>(null);
  const [kind, setKind] = useState<EditorTab>("episode");
  const [folderDraft, setFolderDraft] = useState({
    show_folder_template: DEFAULT_SHOW_FOLDER_TPL,
    season_folder_template: DEFAULT_SEASON_FOLDER_TPL,
  });
  const [fields, setFields] = useState<FieldPayload | null>(null);
  const [validation, setValidation] = useState<{
    errors: string[];
    warnings: string[];
    rendered?: string;
    rendered_path?: string;
  }>({
    errors: [],
    warnings: [],
    rendered: "",
    rendered_path: "",
  });
  const [preview, setPreview] = useState<PreviewResponse | null>(null);
  // 预览页默认看目录树，切到列表只是换展示，不重新请求、不改筛选
  const [viewMode, setViewMode] = useState<"tree" | "list">("tree");
  const [expandedKeys, setExpandedKeys] = useState<string[]>([]);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [configValues, setConfigValues] = useState<Record<string, unknown>>({});
  const [saveAsOpen, setSaveAsOpen] = useState(false);
  const [saveAsName, setSaveAsName] = useState("");
  const [executing, setExecuting] = useState(false);
  const [autoOpen, setAutoOpen] = useState(false);
  const [previewNonce, setPreviewNonce] = useState(0);
  const [explainFiles, setExplainFiles] = useState<string[] | null>(null);
  const [progress, setProgress] = useState<OperationProgress | null>(null);
  const [history, setHistory] = useState<OperationRecord[]>([]);
  const [historyItems, setHistoryItems] = useState<
    Record<string, ExecuteRow[] | "loading">
  >({});
  const [undoing, setUndoing] = useState("");
  const [conflictOpId, setConflictOpId] = useState<string | null>(null);
  const openedConflictRef = useRef<string | null>(null);
  const editorRef = useRef<HTMLTextAreaElement | null>(null);
  const importRef = useRef<HTMLInputElement | null>(null);
  const previewReqRef = useRef(0);
  const explainFilesRef = useRef<string[] | null>(null);
  const skipConfigFetchRef = useRef(false);
  explainFilesRef.current = explainFiles;

  const loadHistory = async () => {
    try {
      const data = await api.history(10);
      setHistory(data.operations);
      if (data.active_operation_id) {
        // 关掉页面再回来：任务还在后台跑，继续显示进度
        const active = await api.progress(data.active_operation_id);
        setProgress(active);
      }
    } catch {
      // 历史记录读取失败不影响主流程
    }
  };

  useEffect(() => {
    loadHistory();
  }, []);

  useEffect(() => {
    if (!focusOperationId) return;
    let cancelled = false;
    api
      .progress(focusOperationId)
      .then((snap) => {
        if (cancelled) return;
        setProgress(snap);
        void loadHistory();
        window.requestAnimationFrame(() => {
          document
            .getElementById("sec-progress")
            ?.scrollIntoView({ behavior: "smooth", block: "nearest" });
        });
      })
      .catch(() => undefined)
      .finally(() => {
        if (!cancelled) onFocusOperationHandled?.();
      });
    return () => {
      cancelled = true;
    };
  }, [focusOperationId, onFocusOperationHandled]);

  const loadHistoryItems = async (operationId: string) => {
    if (historyItems[operationId]) return;
    setHistoryItems((current) => ({ ...current, [operationId]: "loading" }));
    try {
      const detail = await api.historyDetail(operationId);
      setHistoryItems((current) => ({ ...current, [operationId]: detail.items || [] }));
    } catch {
      setHistoryItems((current) => ({ ...current, [operationId]: [] }));
    }
  };

  useEffect(() => {
    setCheckedEntries(scan?.selections?.preview ?? []);
  }, [scan?.scan_id]);

  useEffect(() => {
    const id = progress?.operation_id;
    const status = progress?.status;
    if (!id || !status || !ACTIVE_STATUSES.includes(status)) return;
    let cancelled = false;
    let inFlight = false;
    const timer = window.setInterval(async () => {
      if (inFlight || cancelled) return;
      inFlight = true;
      try {
        const next = await api.progress(id);
        if (cancelled) return;
        setProgress(next);
        if (!ACTIVE_STATUSES.includes(next.status)) {
          await loadHistory();
          // 成功的条目已移出清单，刷新后剩余条目仍在原处
          await reloadQueue();
        }
      } catch {
        // 轮询失败下一次再试
      } finally {
        inFlight = false;
      }
    }, 1200);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [progress?.operation_id, progress?.status, reloadQueue]);

  useEffect(() => {
    api
      .fields()
      .then(setFields)
      .catch((error) => message.error(`读取变量失败：${(error as Error).message}`));
  }, []);

  useEffect(() => {
    if (skipConfigFetchRef.current) {
      skipConfigFetchRef.current = false;
      return;
    }
    api
      .config()
      .then((result) => {
        setConfigValues(result.values);
        setFolderDraft({
          show_folder_template: String(
            result.values["naming.show_folder_template"] ?? DEFAULT_SHOW_FOLDER_TPL,
          ),
          season_folder_template: String(
            result.values["naming.season_folder_template"] ?? DEFAULT_SEASON_FOLDER_TPL,
          ),
        });
      })
      .catch(() => {
        // 读取设置失败时使用后端默认策略，不阻塞预览
      });
  }, [settingsVersion]);

  useEffect(() => {
    const current =
      namingPresets.find((item) => item.id === namingPresetId) ?? namingPresets[0];
    if (current) {
      setDraft(JSON.parse(JSON.stringify(current)) as NamingPreset);
    }
  }, [namingPresetId, namingPresets]);

  // 命名这一层的“已修改”单独算：只比 13 个命名/落点选项 + 3 条模板，
  // 不把工作流设置混进来。
  const NAMING_OPTION_SETTINGS: [keyof NamingPreset["options"], string][] = [
    ["subtitle_mode", "naming.subtitle_mode"],
    ["auto_append_ext", "naming.auto_append_ext"],
    ["auto_episode_padding", "naming.auto_episode_padding"],
    ["max_filename_bytes", "naming.max_filename_bytes"],
    ["forbidden_chars", "naming.forbidden_chars"],
    ["show_folder_template", "naming.show_folder_template"],
    ["season_folder_template", "naming.season_folder_template"],
    ["specials_dir", "naming.specials_dir"],
    ["preserve_structure", "naming.preserve_structure"],
    ["movie_layout", "naming.movie_layout"],
    ["special_folder_suffix", "naming.special_folder_suffix"],
    ["default_season", "parse.default_season"],
    ["special_season_zero", "parse.special_season_zero"],
    ["ova_policy", "parse.ova_policy"],
    ["special_video_policy", "execution.special_video_policy"],
    ["special_folder_conflict", "execution.special_folder_conflict"],
  ];

  const namingDirty = useMemo(() => {
    const current =
      namingPresets.find((item) => item.id === namingPresetId) ?? null;
    if (!current) return { options: 0, templates: 0 };
    const effectiveConfigValues: Record<string, unknown> = {
      ...configValues,
      "naming.show_folder_template": folderDraft.show_folder_template,
      "naming.season_folder_template": folderDraft.season_folder_template,
    };
    const options = NAMING_OPTION_SETTINGS.filter(([option, setting]) => {
      const saved = current.options?.[option];
      const live = effectiveConfigValues[setting];
      if (saved === undefined || live === undefined) return false;
      return String(saved) !== String(live);
    }).length;
    const templates = (["episode", "special", "movie"] as Kind[]).filter(
      (kindKey) =>
        JSON.stringify(current.templates?.[kindKey] ?? {}) !==
        JSON.stringify(draft?.templates?.[kindKey] ?? {}),
    ).length;
    return { options, templates };
  }, [namingPresets, namingPresetId, configValues, folderDraft, draft]);

  const namingDirtyTotal = namingDirty.options + namingDirty.templates;

  const previewEntries = useMemo(
    () => (queue?.entries ?? []).filter((entry) => entry.stage === "preview"),
    [queue],
  );
  const previewEntryIds = useMemo(
    () => previewEntries.map((entry) => entry.entry_id).join(","),
    [previewEntries],
  );
  const hasQueue = Boolean(queue);
  const draftId = draft?.id ?? "";
  const draftTemplatesKey = useMemo(
    () => (draft ? JSON.stringify(draft.templates) : ""),
    [draft?.templates],
  );

  const validateReqRef = useRef(0);
  const isFolderTab = kind === "show_folder" || kind === "season_folder";
  const currentPattern =
    kind === "show_folder"
      ? folderDraft.show_folder_template
      : kind === "season_folder"
        ? folderDraft.season_folder_template
        : (draft?.templates[kind]?.pattern ?? "");
  const currentOutputMode = isFolderTab ? "filename" : (draft?.templates[kind]?.output_mode ?? "filename");

  useEffect(() => {
    if (!draft) return;
    const seq = ++validateReqRef.current;
    const timer = window.setTimeout(async () => {
      try {
        const checked = await api.validate(currentPattern, currentOutputMode, kind, folderDraft);
        if (seq !== validateReqRef.current) return;
        setValidation(checked);
      } catch {
        // 校验失败时保留上次状态，不打断编辑
      }
    }, 180);
    return () => window.clearTimeout(timer);
  }, [
    draftId,
    currentPattern,
    currentOutputMode,
    kind,
    folderDraft.show_folder_template,
    folderDraft.season_folder_template,
    configValues,
  ]);

  useEffect(() => {
    if (!draft) return;
    const seq = ++previewReqRef.current;
    const timer = window.setTimeout(async () => {
      setLoading(true);
      try {
        const result = await api.preview({
          scan_id: scan?.scan_id,
          naming_preset_id: draft.id,
          templates: draft.templates,
          show_folder_template: folderDraft.show_folder_template,
          season_folder_template: folderDraft.season_folder_template,
          file_ids: hasQueue
            ? previewEntries.flatMap((entry) => (entry.is_folder ? [] : entry.file_ids))
            : undefined,
          folder_ids: hasQueue
            ? previewEntries.filter((entry) => entry.is_folder).map((entry) => entry.folder_key || "")
            : undefined,
        });
        if (seq !== previewReqRef.current) return;
        setPreview(result);
        const pendingExplain = explainFilesRef.current;
        if (pendingExplain && pendingExplain.length) {
          const explainSet = new Set(pendingExplain);
          const names = result.rows
            .filter((row) => row.file_id && explainSet.has(row.file_id) && row.new_name)
            .map((row) => row.new_name);
          if (names.length) {
            message.success(`模板已加入区分变量，将生成：${names.slice(0, 4).join(" / ")}`);
          }
          setExplainFiles(null);
        }
      } catch (error) {
        if (seq !== previewReqRef.current) return;
        setExplainFiles(null);
        message.error(`预览失败：${(error as Error).message}`);
      } finally {
        if (seq === previewReqRef.current) setLoading(false);
      }
    }, 450);
    return () => window.clearTimeout(timer);
  }, [
    draftId,
    draftTemplatesKey,
    folderDraft.show_folder_template,
    folderDraft.season_folder_template,
    kind,
    scan?.scan_id,
    configValues,
    hasQueue,
    previewEntryIds,
    previewNonce,
  ]);

  const updateConfig = async (patch: Record<string, unknown>) => {
    const changed = Object.entries(patch).some(([key, value]) => configValues[key] !== value);
    if (!changed) return;
    try {
      const result = await api.saveConfig({ ...configValues, ...patch });
      skipConfigFetchRef.current = true;
      setConfigValues(result.values);
      onSettingsChanged();
      message.success("命名选项已保存，点「保存」写回命名预设后就会显示「和预设一致」");
    } catch (error) {
      message.error(`保存失败：${(error as Error).message}`);
    }
  };

  const currentTemplate: TemplateSpec | null =
    draft && !isFolderTab ? draft.templates[kind] : null;

  const groupedFields = useMemo(() => {
    if (!fields) return [];
    return fields.categories
      .map((category) => ({
        ...category,
        items: fields.fields.filter((field) => field.category === category.key),
      }))
      .filter((group) => group.items.length > 0);
  }, [fields]);

  const patchTemplate = (target: Kind, patch: Partial<TemplateSpec>) => {
    setDraft((previous) =>
      previous
        ? {
            ...previous,
            templates: {
              ...previous.templates,
              [target]: { ...previous.templates[target], ...patch },
            },
          }
        : previous,
    );
  };

  const updateActivePattern = (nextPattern: string) => {
    if (kind === "show_folder") {
      setFolderDraft((prev) => ({ ...prev, show_folder_template: nextPattern }));
      return;
    }
    if (kind === "season_folder") {
      setFolderDraft((prev) => ({ ...prev, season_folder_template: nextPattern }));
      return;
    }
    patchTemplate(kind, { pattern: nextPattern });
  };

  const insertVariable = (key: string) => {
    if (!draft) return;
    const element = editorRef.current;
    const pattern = currentPattern;
    const start = element?.selectionStart ?? pattern.length;
    const end = element?.selectionEnd ?? start;
    const token = `{${key}}`;
    const next = pattern.slice(0, start) + token + pattern.slice(end);
    updateActivePattern(next);
    window.requestAnimationFrame(() => {
      element?.focus();
      element?.setSelectionRange(start + token.length, start + token.length);
    });
  };

  const syncFolderTemplatesToConfig = async () => {
    const showChanged =
      String(configValues["naming.show_folder_template"] ?? DEFAULT_SHOW_FOLDER_TPL) !==
      folderDraft.show_folder_template;
    const seasonChanged =
      String(configValues["naming.season_folder_template"] ?? DEFAULT_SEASON_FOLDER_TPL) !==
      folderDraft.season_folder_template;
    if (!showChanged && !seasonChanged) return;
    const saved = await api.saveConfig({
      ...configValues,
      "naming.show_folder_template": folderDraft.show_folder_template,
      "naming.season_folder_template": folderDraft.season_folder_template,
    });
    skipConfigFetchRef.current = true;
    setConfigValues(saved.values);
  };

  const handleSave = async () => {
    if (!draft) return;
    setSaving(true);
    try {
      // 先把目录格式草稿写入设置，再保存命名预设快照，确保模板与目录格式同步落盘
      await syncFolderTemplatesToConfig();
      await api.updateNamingPreset(draft.id, {
        name: draft.name,
        library_profile: draft.library_profile,
        templates: draft.templates,
      });
      await reloadNamingPresets(draft.id);
      onSettingsChanged();
      message.success("命名预设已保存（文件名模板 + 目录格式 + 命名选项）");
    } catch (error) {
      message.error(`保存失败：${(error as Error).message}`);
    } finally {
      setSaving(false);
    }
  };

  const handleSaveAs = async () => {
    if (!draft) return;
    try {
      await syncFolderTemplatesToConfig();
      const created = await api.createNamingPreset({
        name: saveAsName.trim() || `${draft.name} 副本`,
        library_profile: draft.library_profile,
        templates: draft.templates,
      });
      await reloadNamingPresets(created.id);
      onSettingsChanged();
      setSaveAsOpen(false);
      setSaveAsName("");
      message.success("已另存为新命名预设");
    } catch (error) {
      message.error(`另存失败：${(error as Error).message}`);
    }
  };

  const handleDelete = () => {
    if (!draft) return;
    Modal.confirm({
      title: `删除命名预设「${draft.name}」？`,
      content:
        "删除后无法恢复，当前扫描结果不受影响。如果有工作流预设正在使用它，会提示你先换掉。",
      okButtonProps: { danger: true },
      onOk: async () => {
        try {
          await api.deleteNamingPreset(draft.id);
          await reloadNamingPresets();
          message.success("已删除");
        } catch (error) {
          message.error((error as Error).message);
        }
      },
    });
  };

  const handleDuplicate = async () => {
    if (!draft) return;
    try {
      const created = await api.duplicateNamingPreset(draft.id);
      await reloadNamingPresets(created.id);
      message.success("已复制命名预设");
    } catch (error) {
      message.error((error as Error).message);
    }
  };

  const handleSetDefault = async () => {
    if (!draft) return;
    try {
      await api.setDefaultNamingPreset(draft.id);
      await reloadNamingPresets(draft.id);
      message.success("已设为默认命名预设");
    } catch (error) {
      message.error((error as Error).message);
    }
  };

  const handleExport = async () => {
    try {
      const payload = await api.exportPresets();
      const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = "anime-renamer-presets.json";
      link.click();
      URL.revokeObjectURL(url);
    } catch (error) {
      message.error(`导出失败：${(error as Error).message}`);
    }
  };

  const handleImport = async (file: File) => {
    try {
      const text = await file.text();
      const payload = JSON.parse(text) as Record<string, unknown>;
      const result = await api.importPresets(payload);
      await reloadNamingPresets();
      await onPresetsImported();
      message.success(`已导入 ${result.created} 条预设（命名 + 工作流）`);
    } catch (error) {
      message.error(`导入失败：${(error as Error).message}`);
    }
  };

  const openConflicts = useCallback((operationId: string) => {
    setConflictOpId(operationId);
  }, []);

  const closeConflicts = useCallback(() => {
    setConflictOpId(null);
  }, []);

  useEffect(() => {
    const id = progress?.operation_id;
    if (!id || progress?.status !== "conflict") return;
    if (openedConflictRef.current === id) return;
    openedConflictRef.current = id;
    openConflicts(id);
  }, [progress?.operation_id, progress?.status, openConflicts]);

  const handleConflictResolved = useCallback(
    async (nextProgress: OperationProgress) => {
      openedConflictRef.current = null;
      setConflictOpId(null);
      setProgress(nextProgress);
      await loadHistory();
      await reloadQueue();
    },
    [reloadQueue],
  );

  const addTemplateVariable = (group: DuplicateGroup, key: "resolution" | "group" | "edition") => {
    if (!draft) return;
    const token = `{${key}}`;
    const pattern = draft.templates.episode.pattern;
    setExplainFiles(group.files.map((file) => file.file_id));
    if (pattern.includes(token)) {
      setPreviewNonce((value) => value + 1);
      message.info(`正片模板里已经有 ${token}，重新生成预览看看名字`);
      return;
    }
    patchTemplate("episode", { pattern: `${pattern} - ${token}` });
    message.success(`已把 ${token} 加入正片模板（还没保存），正在重新生成预览`);
  };

  const recheckAfterExecute = async () => {
    if (!scan) return;
    try {
      const result = await api.recheck(scan.scan_id);
      message.success(
        `核对完成：还在 ${result.check.ok} 个，已移动 ${result.check.moved} 个，缺失 ${result.check.missing} 个`,
      );
      const fresh = await api.getScan(scan.scan_id);
      onScan(fresh);
      await reloadQueue();
    } catch (error) {
      message.error(`核对失败：${(error as Error).message}`);
    }
  };

  const handleExecute = () => {
    if (!draft) return;
    if (!scan) {
      message.warning("请先在「扫描」页扫描真实文件，内置示例不能执行");
      return;
    }
    if (progress && ACTIVE_STATUSES.includes(progress.status)) {
      message.warning("已有执行任务在进行，请等它完成或取消");
      return;
    }
    const selected = previewEntries.filter((entry) => checkedEntries.includes(entry.entry_id));
    const selectedIds = new Set(selected.map((entry) => entry.entry_id));
    const candidateRows = queue
      ? (preview?.rows ?? []).filter((row) => row.entry_id && selectedIds.has(row.entry_id))
      : (preview?.rows ?? []);
    const unresolved = candidateRows.filter(
      (row) =>
        row.status === "error" && (row.messages ?? []).some((text) => text.startsWith("重复集（")),
    );
    if (unresolved.length) {
      message.warning("勾选的条目里有还没处理的重复集，请先在上方的「重复集提示」里选择处理方式");
      return;
    }
    const ready = candidateRows.filter((row) => row.action === "rename" && row.status !== "error");
    if (!ready.length) {
      message.warning(queue ? "勾选的条目里没有可执行的文件" : "当前没有可执行的文件");
      return;
    }
    const selectedFileIds = selected.flatMap((entry) => (entry.is_folder ? [] : entry.file_ids));
    const selectedFolderIds = selected
      .filter((entry) => entry.is_folder)
      .map((entry) => entry.folder_key || "");
    const runExecute = async (confirmRisks: boolean) => {
      const result = await api.execute({
        scan_id: scan.scan_id,
        naming_preset_id: draft.id,
        templates: draft.templates,
        show_folder_template: folderDraft.show_folder_template,
        season_folder_template: folderDraft.season_folder_template,
        file_ids: queue ? selectedFileIds : undefined,
        folder_ids: queue ? selectedFolderIds : undefined,
        confirm_risks: confirmRisks,
      });
      if (result.needs_confirmation) {
        const risks = result.risks ?? [];
        Modal.confirm({
          title: "执行前检查发现风险",
          width: 640,
          okText: "仍然继续",
          cancelText: "取消",
          content: (
            <div>
              <div style={{ marginBottom: 8 }}>
                发现 {risks.length} 条需要留意的情况，不会自动中止：
              </div>
              <ul style={{ paddingLeft: 18, maxHeight: 260, overflow: "auto", color: "var(--ani-warning-text)" }}>
                {risks.map((risk, index) => (
                  <li key={`${risk.code}-${index}`} style={{ marginBottom: 4 }}>
                    {risk.message}
                  </li>
                ))}
              </ul>
              <div style={{ marginTop: 8, color: "var(--ani-text-tertiary)" }}>
                选择「仍然继续」会按原计划执行；「取消」不会改动任何文件。
              </div>
            </div>
          ),
          onOk: async () => {
            setExecuting(true);
            try {
              await runExecute(true);
            } catch (error) {
              message.error(`执行失败：${(error as Error).message}`);
            } finally {
              setExecuting(false);
            }
          },
        });
        return;
      }
      if (result.operation_id) {
        message.success(
          `任务已开始：共 ${result.total ?? 0} 个条目，分 ${result.batch_count ?? 1} 批执行`,
        );
        setProgress(await api.progress(result.operation_id));
      } else {
        message.info(result.message ?? "没有可执行的文件");
      }
      await loadHistory();
    };
    Modal.confirm({
      title: "确认执行改名 / 移动？",
      content: (
        <div>
          <div>
            将处理 {queue ? selected.length : ready.length} 个勾选条目（{ready.length} 个文件）。
          </div>
          <div style={{ marginTop: 6, color: "var(--ani-text-tertiary)" }}>
            目标已存在的文件不会打断任务，会先标记成「冲突，待处理」继续往下跑；
            全部结束后统一弹出冲突面板，由你决定跳过 / 覆盖 / 生成副本或合并。
            任务在后台分批执行，关掉页面也会继续，执行记录可撤销。
          </div>
        </div>
      ),
      okText: "开始执行",
      onOk: async () => {
        setExecuting(true);
        try {
          await runExecute(false);
        } catch (error) {
          message.error(`执行失败：${(error as Error).message}`);
          throw error;
        } finally {
          setExecuting(false);
        }
      },
    });
  };

  const handlePause = async (operationId: string) => {
    setUndoing(operationId);
    try {
      const result = await api.pause(operationId);
      message.info(result.message ?? "已请求暂停：当前文件处理完就会停下");
      setProgress(await api.progress(operationId));
      await loadHistory();
    } catch (error) {
      message.error(`暂停失败：${(error as Error).message}`);
    } finally {
      setUndoing("");
    }
  };

  const handleContinue = async (operationId: string) => {
    setUndoing(operationId);
    try {
      await api.continueRun(operationId);
      message.success("已继续执行");
      setProgress(await api.progress(operationId));
      await loadHistory();
    } catch (error) {
      message.error(`继续失败：${(error as Error).message}`);
    } finally {
      setUndoing("");
    }
  };

  const handleCancel = (operationId: string) => {
    Modal.confirm({
      title: "取消这次任务？",
      content:
        "已完成的文件不会自动回滚；取消后任务不能再续跑。记录会保留，之后可以在「执行记录」里手动撤销。",
      okText: "取消任务",
      okButtonProps: { danger: true },
      cancelText: "再想想",
      onOk: async () => {
        setUndoing(operationId);
        try {
          const result = await api.cancel(operationId);
          message.info(result.message ?? "已请求取消");
          setProgress(await api.progress(operationId));
          await loadHistory();
        } catch (error) {
          message.error(`取消失败：${(error as Error).message}`);
          throw error;
        } finally {
          setUndoing("");
        }
      },
    });
  };

  const handleUndo = (operationId: string) => {
    Modal.confirm({
      title: "撤销这次执行？",
      content: "会按记录把文件移回原路径；如果原路径已被占用则自动跳过。",
      okText: "撤销",
      onOk: async () => {
        setUndoing(operationId);
        try {
          const result = await api.undo(operationId);
          message.success(
            `撤销完成：还原 ${result.counts.done} 个，跳过 ${result.counts.skipped} 个，失败 ${result.counts.failed} 个`,
          );
          setProgress(null);
          await loadHistory();
        } catch (error) {
          message.error(`撤销失败：${(error as Error).message}`);
          throw error;
        } finally {
          setUndoing("");
        }
      },
    });
  };

  const handleResume = (operationId: string) => {
    Modal.confirm({
      title: "续跑剩下的文件？",
      content:
        "会先核对目录组有没有被删除或改动；只处理还没完成的条目，已经成功的不会重复移动。",
      okText: "续跑",
      onOk: async () => {
        setUndoing(operationId);
        try {
          const result = await api.resume(operationId);
          if (result.message) {
            message.info(result.message);
          } else {
            message.success("已开始续跑");
            setProgress(await api.progress(operationId));
          }
          await loadHistory();
        } catch (error) {
          message.error(`续跑失败：${(error as Error).message}`);
          throw error;
        } finally {
          setUndoing("");
        }
      },
    });
  };

  const rowsByEntry = useMemo(() => {
    const map = new Map<string, PreviewRow[]>();
    for (const row of preview?.rows ?? []) {
      const key = row.entry_id || "";
      if (!key) continue;
      const list = map.get(key) ?? [];
      list.push(row);
      map.set(key, list);
    }
    return map;
  }, [preview]);

  const entryMetaById = useMemo(() => {
    const map = new Map<
      string,
      { main: PreviewRow | undefined; subtitleCount: number; rowStatus: "error" | "warning" | undefined }
    >();
    for (const [entryId, rows] of rowsByEntry.entries()) {
      let main: PreviewRow | undefined;
      let subtitleCount = 0;
      let hasError = false;
      let hasWarning = false;
      for (const row of rows) {
        if (!main && row.category === "video") main = row;
        if (row.category === "subtitle") subtitleCount += 1;
        if (row.status === "error") hasError = true;
        else if (row.status === "warning") hasWarning = true;
      }
      map.set(entryId, {
        main: main ?? rows[0],
        subtitleCount,
        rowStatus: hasError ? "error" : hasWarning ? "warning" : undefined,
      });
    }
    return map;
  }, [rowsByEntry]);

  const fileById = useMemo(
    () => new Map<string, ParsedFile>((scan?.files ?? []).map((file) => [file.id, file])),
    [scan],
  );

  const previewEntryIdSet = useMemo(
    () => new Set(previewEntries.map((entry) => entry.entry_id)),
    [previewEntries],
  );
  const activeChecked = useMemo(
    () => checkedEntries.filter((id) => previewEntryIdSet.has(id)),
    [checkedEntries, previewEntryIdSet],
  );
  const activeCheckedSet = useMemo(() => new Set(activeChecked), [activeChecked]);

  // 目录树：根节点就是扫描时设定的目标文件夹，多组并排；文件按目标路径挂到文件夹下
  const previewTree = useMemo(() => {
    interface FolderNode {
      key: string;
      name: string;
      folders: Map<string, FolderNode>;
      files: { key: string; name: string; row: PreviewRow }[];
    }
    const normalize = (value: string) => value.replace(/\\/g, "/").replace(/\/+$/, "");
    const make = (key: string, name: string): FolderNode => ({
      key,
      name,
      folders: new Map(),
      files: [],
    });
    const roots = new Map<string, FolderNode>();
    const targets = (scan?.groups ?? [])
      .map((group) => normalize(group.target || ""))
      .filter(Boolean);

    const rows = preview?.rows ?? [];
    for (let rowIndex = 0; rowIndex < rows.length; rowIndex += 1) {
      const row = rows[rowIndex];
      const target = normalize(row.new_path || "");
      if (!target) continue;
      const owner = targets.find(
        (item) => target === item || target.startsWith(`${item}/`),
      );
      const rootKey = owner ?? (target.slice(0, target.lastIndexOf("/")) || target);
      let root = roots.get(rootKey);
      if (!root) {
        root = make(rootKey, rootKey);
        roots.set(rootKey, root);
      }
      const relative = target.slice(rootKey.length).replace(/^\/+/, "");
      const parts = relative.split("/").filter(Boolean);
      let cursor = root;
      for (let index = 0; index < Math.max(parts.length - 1, 0); index += 1) {
        const part = parts[index];
        let child = cursor.folders.get(part);
        if (!child) {
          child = make(`${cursor.key}/${part}`, part);
          cursor.folders.set(part, child);
        }
        cursor = child;
      }
      const fileName = parts[parts.length - 1] || row.new_name || "（未命名）";
      const rowUid = row.file_id || row.entry_id || String(rowIndex);
      cursor.files.push({
        key: `${cursor.key}::${rowUid}::${fileName}::${rowIndex}`,
        name: fileName,
        row,
      });
    }

    const folderKeys: string[] = [];
    const leafEntries: { key: string; entryId: string }[] = [];
    const nodeEntryIds = new Map<string, string[]>();
    const allSelectableIds = new Set<string>();
    const leafTitle = (row: PreviewRow, name: string) => (
      <Space size={6}>
        <FileOutlined />
        <span className="preview-name">{name}</span>
        {row.status === "error" && <Tag color="red">需处理</Tag>}
        {row.status === "warning" && <Tag color="orange">注意</Tag>}
        {row.action === "skip" && row.status === "ok" && <Tag>跳过</Tag>}
        <Text type="secondary" style={{ fontSize: 12 }}>
          {CATEGORY_LABELS[row.category] ?? row.category}
        </Text>
      </Space>
    );
    const convert = (node: FolderNode): { data: DataNode; count: number; entryIds: string[] } => {
      folderKeys.push(node.key);
      const folders = [...node.folders.values()].sort((a, b) =>
        a.name.localeCompare(b.name, "zh"),
      );
      const files = [...node.files].sort((a, b) => a.name.localeCompare(b.name, "zh"));
      let totalCount = files.length;
      const folderEntrySet = new Set<string>();
      const childNodes: DataNode[] = [];
      for (const folder of folders) {
        const sub = convert(folder);
        totalCount += sub.count;
        for (const id of sub.entryIds) folderEntrySet.add(id);
        childNodes.push(sub.data);
      }
      for (const file of files) {
        const entryId =
          file.row.entry_id && previewEntryIdSet.has(file.row.entry_id) ? file.row.entry_id : "";
        if (entryId) {
          folderEntrySet.add(entryId);
          allSelectableIds.add(entryId);
          leafEntries.push({ key: file.key, entryId });
          nodeEntryIds.set(file.key, [entryId]);
        }
        childNodes.push({
          key: file.key,
          isLeaf: true,
          disableCheckbox: !entryId,
          title: leafTitle(file.row, file.name),
        });
      }
      const folderEntryIds = [...folderEntrySet];
      nodeEntryIds.set(node.key, folderEntryIds);
      return {
        count: totalCount,
        entryIds: folderEntryIds,
        data: {
          key: node.key,
          disableCheckbox: folderEntryIds.length === 0,
          title: (
            <Space size={6}>
              <FolderOutlined />
              <span>{node.name}</span>
              <Text type="secondary" style={{ fontSize: 12 }}>
                {totalCount} 个文件
              </Text>
            </Space>
          ),
          children: childNodes,
        },
      };
    };
    const rootNodes = [...roots.values()].sort((a, b) => a.key.localeCompare(b.key, "zh"));
    return {
      treeData: rootNodes.map((node) => convert(node).data),
      folderKeys,
      leafEntries,
      nodeEntryIds,
      selectableEntryIds: [...allSelectableIds],
      total: preview?.rows?.length ?? 0,
    };
  }, [preview, scan, previewEntryIdSet]);

  const treeCheckedKeys = useMemo(
    () =>
      previewTree.leafEntries
        .filter((item) => activeCheckedSet.has(item.entryId))
        .map((item) => item.key),
    [previewTree.leafEntries, activeCheckedSet],
  );

  const treeSelectedEntryCount = useMemo(
    () => previewTree.selectableEntryIds.filter((id) => activeCheckedSet.has(id)).length,
    [previewTree.selectableEntryIds, activeCheckedSet],
  );

  useEffect(() => {
    // 新预览默认全部展开；切换视图不会重置用户的展开/收起
    setExpandedKeys(previewTree.folderKeys);
  }, [previewTree]);

  const checkedEntrySet = useMemo(() => new Set(checkedEntries), [checkedEntries]);
  const selectionFilterActive = filters.selection !== "all";
  const selectionDep = selectionFilterActive ? checkedEntrySet : null;

  const filteredEntries = useMemo(
    () =>
      previewEntries.filter((entry) => {
        const meta = entryMetaById.get(entry.entry_id);
        return entryMatches(entry, filters, {
          file: fileById.get(entry.file_ids[0] ?? ""),
          rowStatus: meta?.rowStatus,
          selected: selectionDep ? selectionDep.has(entry.entry_id) : false,
        });
      }),
    [previewEntries, entryMetaById, filters, selectionDep, fileById],
  );

  const groupOptions = useMemo(
    () =>
      (scan?.groups ?? []).map((group) => ({
        value: group.id,
        label: group.name,
      })),
    [scan],
  );

  const filteredSelected = useMemo(
    () => filteredEntries.filter((entry) => checkedEntrySet.has(entry.entry_id)).length,
    [filteredEntries, checkedEntrySet],
  );

  const previewGroups = useMemo(() => {
    const map = new Map<string, QueueEntry[]>();
    for (const entry of filteredEntries) {
      const key = entry.work_key || entry.group_id || "unknown";
      const list = map.get(key) ?? [];
      list.push(entry);
      map.set(key, list);
    }
    return Array.from(map.entries()).map(([key, entries]) => ({
      key,
      title: entries[0]?.title || "未命名作品",
      year: entries[0]?.year,
      entries: [...entries].sort(
        (left, right) =>
          (left.season ?? 0) - (right.season ?? 0) || (left.episode ?? 0) - (right.episode ?? 0),
      ),
    }));
  }, [filteredEntries]);

  const selectedPreviewEntries = useMemo(
    () => previewEntries.filter((entry) => activeCheckedSet.has(entry.entry_id)),
    [previewEntries, activeCheckedSet],
  );

  const handleScrape = async (operationId: string) => {
    setUndoing(operationId);
    let polling = false;
    let timer: number | null = null;
    try {
      const initial = await api.progress(operationId).catch(() => null);
      if (initial) {
        setProgress({
          ...initial,
          summary: {
            ...initial.summary,
            scrape_progress: {
              status: "running",
              total_works: 0,
              done_works: 0,
              total_steps: 0,
              done_steps: 0,
              nfo_written: 0,
              images_downloaded: 0,
              skipped: 0,
              failed: 0,
              current_work: "",
              current_item: "正在准备刮削…",
            },
          },
        });
        window.requestAnimationFrame(() => {
          document.getElementById("sec-progress")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
        });
      }
      timer = window.setInterval(async () => {
        if (polling) return;
        polling = true;
        try {
          const snap = await api.progress(operationId);
          setProgress(snap);
        } catch {
          // 轮询偶发失败忽略，等下一次刷新
        } finally {
          polling = false;
        }
      }, 600);

      const result = await api.scrapeOperation(operationId);
      const s = result.scrape;
      if (s.works_scraped === 0 && s.failed === 0) {
        message.info("没有可刮削的已匹配视频条目（请确认作品已关联 TMDB 或 Bangumi ID）");
      } else if (s.failed > 0) {
        message.warning(
          `刮削完成：NFO ${s.nfo_written} 个，图片 ${s.images_downloaded} 张，失败 ${s.failed} 项`,
        );
      } else {
        message.success(
          `刮削完成：${s.works_scraped} 部作品，写入 NFO ${s.nfo_written} 个，下载图片 ${s.images_downloaded} 张`,
        );
      }
      const latest = await api.progress(operationId).catch(() => null);
      if (latest) setProgress(latest);
      await loadHistory();
    } catch (error) {
      message.error(`刮削失败：${(error as Error).message}`);
    } finally {
      if (timer !== null) window.clearInterval(timer);
      setUndoing("");
    }
  };

  const openAutoExecute = () => {
    if (!scan) {
      message.warning("请先在「扫描」页扫描真实文件，内置示例不能执行");
      return;
    }
    if (preview?.is_sample) {
      message.warning("当前是内置示例数据，不能自动执行");
      return;
    }
    if (progress && ACTIVE_STATUSES.includes(progress.status)) {
      message.warning("已有执行任务在进行，请等它完成或取消");
      return;
    }
    setAutoOpen(true);
  };

  const closeAutoExecute = useCallback(() => setAutoOpen(false), []);

  const handleAutoExecuteStarted = useCallback(async (operationId?: string) => {
    if (operationId) setProgress(await api.progress(operationId));
    await loadHistory();
  }, []);

  const persistSelection = (ids: string[]) => {
    if (scan) void api.saveSelection(scan.scan_id, "preview", ids).catch(() => undefined);
  };

  const toggleEntry = (entryId: string, on: boolean) => {
    const next = on ? [...checkedEntries, entryId] : checkedEntries.filter((id) => id !== entryId);
    setCheckedEntries(next);
    persistSelection(next);
  };

  const toggleMany = (entryIds: string[], on: boolean) => {
    const rest = checkedEntries.filter((id) => !entryIds.includes(id));
    const next = on ? [...rest, ...entryIds] : rest;
    setCheckedEntries(next);
    persistSelection(next);
  };

  const previewColumns: ColumnsType<QueueEntry> = [
    {
      title: "",
      width: 40,
      render: (_, entry) => (
        <Checkbox
          checked={activeCheckedSet.has(entry.entry_id)}
          onChange={(event) => toggleEntry(entry.entry_id, event.target.checked)}
        />
      ),
    },
    {
      title: "条目",
      width: 260,
      render: (_, entry) => (
        <div>
          <div className="preview-name">
            {entry.is_folder ? "[素材文件夹] " : ""}
            {entry.filename}
          </div>
          <div className="path-text">{entry.rel_path}</div>
        </div>
      ),
    },
    {
      title: "新名称 / 目标路径",
      render: (_, entry) => {
        const main = entryMetaById.get(entry.entry_id)?.main;
        if (!main) {
          return <Text type="warning">没有预览结果（可能缺少作品信息）</Text>;
        }
        return (
          <div>
            <div className="preview-name" style={{ opacity: main.action === "skip" ? 0.55 : 1 }}>
              {main.new_name || "-"}
              {main.action === "skip" && "（不改名）"}
            </div>
            {main.new_path && main.new_path !== main.original_path && (
              <div className="path-text">{main.new_path}</div>
            )}
          </div>
        );
      },
    },
    {
      title: "字幕",
      width: 92,
      render: (_, entry) => {
        const count = entryMetaById.get(entry.entry_id)?.subtitleCount ?? 0;
        return count ? <Tag color="cyan">{count} 个（跟随）</Tag> : <Text type="secondary">-</Text>;
      },
    },
    {
      title: "状态",
      width: 100,
      render: (_, entry) => {
        const main = entryMetaById.get(entry.entry_id)?.main;
        const meta = STATUS_TAGS[main?.status ?? "error"] ?? STATUS_TAGS.error;
        return <Tag color={meta.color}>{meta.label}</Tag>;
      },
    },
    {
      title: "提示",
      render: (_, entry) => {
        const main = entryMetaById.get(entry.entry_id)?.main;
        const messages = [...(main?.messages ?? [])];
        if (entry.result?.message && entry.result.status !== "done") {
          messages.push(entry.result.message);
        }
        return messages.length ? (
          <Text type="secondary">{messages.join("；")}</Text>
        ) : (
          <Text type="secondary">-</Text>
        );
      },
    },
  ];

  if (!namingPresets.length) {
    return <Empty description="还没有命名预设，请检查后端是否正常" />;
  }

  return (
    <PageSections
      items={[
        { id: "sec-preset", label: "命名预设" },
        { id: "sec-editor", label: "模板编辑" },
        { id: "sec-preview", label: "实时预览" },
        ...(progress ? [{ id: "sec-progress", label: "执行进度" }] : []),
        { id: "sec-history", label: "执行记录" },
      ]}
      primaryAction={{
        label: "执行",
        hint: `${activeChecked.length}/${previewEntries.length}`,
        disabled:
          !scan ||
          Boolean(preview?.is_sample) ||
          Boolean(progress && ACTIVE_STATUSES.includes(progress.status)) ||
          (queue ? activeChecked.length === 0 : false),
        loading: executing,
        onClick: handleExecute,
      }}
    >
    <Space direction="vertical" size={14} style={{ width: "100%" }}>
      <div id="sec-preset" data-section className="ani-preset-bar">
        <Row gutter={[12, 8]} align="middle">
          <Col flex="auto">
            <Space wrap size={8}>
              <Text strong>命名预设</Text>
              <Select
                style={{ minWidth: 210 }}
                value={draft?.id}
                onChange={onNamingPresetChange}
                options={namingPresets.map((item) => ({
                  value: item.id,
                  label: `${item.name}${item.is_default ? "（默认）" : ""}`,
                }))}
              />
              <Input
                style={{ width: 190 }}
                value={draft?.name ?? ""}
                onChange={(event) =>
                  setDraft((previous) =>
                    previous ? { ...previous, name: event.target.value } : previous,
                  )
                }
                placeholder="命名预设名称"
              />
              {draft?.is_default && (
                <Tag color="gold" style={{ marginInlineEnd: 0 }}>
                  默认
                </Tag>
              )}
              {namingDirtyTotal > 0 ? (
                <Tag color="gold" style={{ marginInlineEnd: 0 }}>
                  已修改（{namingDirtyTotal} 项）
                </Tag>
              ) : (
                <Tag color="green" style={{ marginInlineEnd: 0 }}>
                  和预设一致
                </Tag>
              )}
            </Space>
          </Col>
          <Col>
            <Space wrap size={6}>
              <Button type="primary" icon={<SaveOutlined />} loading={saving} onClick={handleSave}>
                保存
              </Button>
              <Button onClick={() => setSaveAsOpen(true)}>另存为</Button>
              <Button icon={<CopyOutlined />} onClick={handleDuplicate}>
                复制
              </Button>
              <Tooltip title="扫描后默认使用该预设">
                <Button icon={<StarOutlined />} onClick={handleSetDefault} disabled={draft?.is_default}>
                  设为默认
                </Button>
              </Tooltip>
              <Button icon={<DownloadOutlined />} onClick={handleExport}>
                导出
              </Button>
              <Button icon={<UploadOutlined />} onClick={() => importRef.current?.click()}>
                导入
              </Button>
              <Button danger icon={<DeleteOutlined />} onClick={handleDelete}>
                删除
              </Button>
            </Space>
          </Col>
        </Row>
      </div>

      <Card
        id="sec-editor"
        data-section
        title="模板编辑"
        extra={
          <Segmented
            size="small"
            value={kind}
            onChange={(value) => setKind(value as EditorTab)}
            options={EDITOR_TABS.map((item) => ({ label: item.label, value: item.key }))}
          />
        }
      >
        <Row gutter={[16, 12]} align="top">
          <Col xs={24} lg={11}>
            {currentTemplate?.legacy_dir && (
              <Alert
                type="info"
                showIcon
                style={{ marginBottom: 10 }}
                message="这个预设还带着旧版的目录写法"
                description={`旧目录部分：${currentTemplate.legacy_dir}。保存预设后旧目录部分会被丢弃。`}
              />
            )}
            <textarea
              ref={editorRef}
              className="template-editor"
              value={currentPattern}
              onChange={(event) => updateActivePattern(event.target.value)}
              spellCheck={false}
              placeholder={
                kind === "show_folder"
                  ? "例如 {series} ({year}) 或 [{year}] {series}"
                  : kind === "season_folder"
                    ? "例如 Season {season:02} 或 第{season:02}季"
                    : "例如 {series} - S{season:02}E{episode:02}"
              }
            />
            <div style={{ marginTop: 6 }}>
              <Text type="secondary" style={{ fontSize: 12 }}>
                {kind === "show_folder"
                  ? "编辑作品根目录文件夹名；支持 {series}、{original_title}、{year}、{tmdb_id} 等变量，空值自动折叠。"
                  : kind === "season_folder"
                    ? "编辑正片季文件夹名；支持 {season}、{season:02} 等变量，特典季由下方「特典目录名」控制。"
                    : "编辑文件名；支持 {变量} 与 {变量:02} 补零，空值自动折叠。"}
              </Text>
            </div>
            <div
              style={{
                marginTop: 10,
                padding: "10px 12px",
                borderRadius: 8,
                background: "var(--ani-subtle-bg)",
                border: "1px solid var(--ani-border)",
              }}
            >
              <Space size={6} align="center" style={{ marginBottom: 6 }}>
                <Text strong style={{ fontSize: 12 }}>
                  模板效果预览
                </Text>
                <Tag color="blue" style={{ marginInlineEnd: 0, fontSize: 11 }}>
                  {EDITOR_TABS.find((item) => item.key === kind)?.label ?? "剧集"}示例
                </Tag>
              </Space>
              {validation.rendered ? (
                <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
                  <div
                    className="mono"
                    style={{ fontSize: 13, fontWeight: 600, wordBreak: "break-all" }}
                  >
                    {validation.rendered}
                  </div>
                  {validation.rendered_path && (
                    <Text
                      type="secondary"
                      className="mono"
                      style={{ fontSize: 11.5, wordBreak: "break-all" }}
                    >
                      输出路径：{validation.rendered_path}
                    </Text>
                  )}
                </div>
              ) : (
                <Text type="secondary" style={{ fontSize: 12 }}>
                  {validation.errors.length > 0 ? "模板存在错误，修正后显示预览效果" : "输入模板后自动显示效果预览"}
                </Text>
              )}
              {(() => {
                const liveRow =
                  !preview?.is_sample && !isFolderTab
                    ? (preview?.rows ?? []).find(
                        (row) =>
                          row.category === "video" &&
                          row.kind === kind &&
                          row.action === "rename" &&
                          row.new_name,
                      )
                    : undefined;
                if (!liveRow) return null;
                return (
                  <div
                    style={{
                      marginTop: 8,
                      paddingTop: 8,
                      borderTop: "1px dashed var(--ani-border)",
                    }}
                  >
                    <Space size={6} align="center" style={{ marginBottom: 2 }}>
                      <Tag color="green" style={{ marginInlineEnd: 0, fontSize: 11 }}>
                        当前扫描样例
                      </Tag>
                      <Text
                        className="mono"
                        style={{ fontSize: 12, wordBreak: "break-all" }}
                      >
                        {liveRow.new_name}
                      </Text>
                    </Space>
                  </div>
                );
              })()}
            </div>
            {validation.errors.length > 0 && (
              <Alert
                type="error"
                showIcon
                style={{ marginTop: 10 }}
                message="模板存在问题"
                description={validation.errors.join("；")}
              />
            )}
            {validation.errors.length === 0 && validation.warnings.length > 0 && (
              <Alert
                type="warning"
                showIcon
                style={{ marginTop: 10 }}
                message={validation.warnings.join("；")}
              />
            )}
          </Col>
          <Col xs={24} lg={13}>
            <Text
              type="secondary"
              style={{ display: "block", fontSize: 12, marginBottom: 8 }}
            >
              可用变量（点击插入光标位置）
            </Text>
            {groupedFields.map((group) => (
              <div key={group.key} style={{ marginBottom: 8 }}>
                <Text
                  type="secondary"
                  style={{ display: "block", fontSize: 11.5, marginBottom: 4 }}
                >
                  {group.label}
                </Text>
                <div className="variable-panel">
                  {group.items.map((field) => (
                    <Tooltip
                      key={field.key}
                      title={`${field.description}（示例：${field.example}）`}
                    >
                      <button
                        type="button"
                        className="variable-chip"
                        onClick={() => insertVariable(field.key)}
                      >
                        {`{${field.key}}`}
                      </button>
                    </Tooltip>
                  ))}
                </div>
              </div>
            ))}
          </Col>
        </Row>

        <NamingOptionsPanel
          configValues={configValues}
          onUpdateConfig={(patch) => void updateConfig(patch)}
        />
      </Card>

      <Card
        id="sec-preview"
        data-section
        title="实时预览"
              extra={
                <Space wrap size={8}>
                  {preview?.is_sample && <Tag style={{ marginInlineEnd: 0 }}>内置示例</Tag>}
                  {!preview?.is_sample && scan && (
                    <Tag color="blue" style={{ marginInlineEnd: 0 }}>
                      当前扫描
                    </Tag>
                  )}
                  {preview && (
                    <Space size={4} style={{ fontSize: 12 }}>
                      <Tag color="success" style={{ marginInlineEnd: 0 }}>
                        可执行 {preview.summary.ok}
                      </Tag>
                      {preview.summary.warning > 0 && (
                        <Tag color="warning" style={{ marginInlineEnd: 0 }}>
                          注意 {preview.summary.warning}
                        </Tag>
                      )}
                      {preview.summary.error > 0 && (
                        <Tag color="error" style={{ marginInlineEnd: 0 }}>
                          冲突 {preview.summary.error}
                        </Tag>
                      )}
                      {preview.summary.skip > 0 && (
                        <Tag style={{ marginInlineEnd: 0 }}>跳过 {preview.summary.skip}</Tag>
                      )}
                    </Space>
                  )}
                  {!scan && (
                    <Button size="small" type="link" onClick={onGoScan}>
                      去扫描真实文件
                    </Button>
                  )}
                  <Tooltip title="硬链接会在目标目录创建新文件名并保留源文件继续做种，不占双倍空间">
                    <Segmented
                      size="small"
                      value={String(configValues["execution.transfer_mode"] ?? "move")}
                      onChange={(value) => updateConfig({ "execution.transfer_mode": String(value) })}
                      options={[
                        { label: "移动", value: "move" },
                        { label: "硬链接", value: "hardlink" },
                      ]}
                    />
                  </Tooltip>
                  <Tooltip title="执行完成后自动生成 NFO 并下载海报/背景图/季海报/剧照">
                    <Checkbox
                      checked={Boolean(configValues["scraper.enabled"])}
                      onChange={(event) => updateConfig({ "scraper.enabled": event.target.checked })}
                    >
                      自动刮削
                    </Checkbox>
                  </Tooltip>
                  <Tooltip title="先看四项门槛，全绿才能授权；每次授权只能用一次">
                    <Button
                      size="small"
                      icon={<SafetyCertificateOutlined />}
                      onClick={() => void openAutoExecute()}
                    >
                      自动执行（需授权）
                    </Button>
                  </Tooltip>
                </Space>
              }
            >
        <Space wrap style={{ marginBottom: 12 }} align="center">
          <Segmented
            value={viewMode}
            onChange={(value) => setViewMode(value as "tree" | "list")}
            options={[
              { label: "目录树", value: "tree" },
              { label: "文件对比", value: "list" },
            ]}
          />
          {viewMode === "list" ? (
            <>
              <Text type="secondary">
                本页只包含从「匹配作品」带出来的条目。已选（筛选后）{filteredSelected} / 筛选结果{" "}
                {filteredEntries.length} / 总已选 {activeChecked.length}
              </Text>
              <Button size="small" onClick={() => toggleMany(previewEntries.map((entry) => entry.entry_id), true)}>
                全选本页
              </Button>
              <Button size="small" onClick={() => toggleMany(previewEntries.map((entry) => entry.entry_id), false)}>
                全不选
              </Button>
            </>
          ) : (
            <Text type="secondary">
              共 {previewTree.total} 个文件；根节点是扫描时设定的目标文件夹，默认全部展开。
            </Text>
          )}
        </Space>

        {preview?.duplicates && preview.duplicates.length > 0 && (
          <DuplicatesCard
            scanId={scan?.scan_id}
            duplicates={preview.duplicates}
            onDecisionSaved={() => setPreviewNonce((value) => value + 1)}
            onAddTemplateVariable={addTemplateVariable}
          />
        )}

        {viewMode === "list" ? (
          <>
        <ListFilterBar
          value={filters}
          onChange={setFilters}
          groupOptions={groupOptions}
          selectedCount={filteredSelected}
          totalCount={filteredEntries.length}
        />
        {previewEntries.length === 0 ? (
          <Empty description="本页还没有条目，请先在「匹配作品」页勾选作品并点「下一步：带出」" />
        ) : filteredEntries.length === 0 ? (
          <Empty description="没有符合筛选条件的条目" />
        ) : (
          <>
            <div
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                gap: 10,
                flexWrap: "wrap",
                padding: "7px 12px",
                marginBottom: 8,
                borderRadius: 8,
                background: "var(--ani-subtle)",
                border: "1px solid var(--ani-border)",
              }}
            >
              <Checkbox
                checked={filteredEntries.length > 0 && filteredSelected === filteredEntries.length}
                indeterminate={filteredSelected > 0 && filteredSelected < filteredEntries.length}
                onChange={(event) =>
                  toggleMany(
                    filteredEntries.map((entry) => entry.entry_id),
                    event.target.checked,
                  )
                }
              >
                <Text strong style={{ fontSize: 13 }}>
                  全选当前列表
                </Text>
                <Text type="secondary" style={{ marginLeft: 8, fontSize: 12 }}>
                  已选 {filteredSelected} / {filteredEntries.length} 项（共 {previewGroups.length} 组）
                </Text>
              </Checkbox>
            </div>
            <Collapse
              defaultActiveKey={previewGroups.map((group) => group.key)}
              items={previewGroups.map((group) => {
                const ids = group.entries.map((entry) => entry.entry_id);
                const picked = ids.filter((id) => activeChecked.includes(id)).length;
                return {
                  key: group.key,
                  label: (
                    <Space size={8} wrap>
                      <span onClick={(event) => event.stopPropagation()}>
                        <Checkbox
                          checked={ids.length > 0 && picked === ids.length}
                          indeterminate={picked > 0 && picked < ids.length}
                          onChange={(event) => toggleMany(ids, event.target.checked)}
                        />
                      </span>
                      <Text strong>{group.title}</Text>
                      {group.year && <Tag color="blue">{group.year}</Tag>}
                      <Tag>{ids.length} 个条目</Tag>
                      {picked > 0 && <Tag color="green">已选 {picked}</Tag>}
                    </Space>
                  ),
                children: (
                  <Table
                    rowKey="entry_id"
                    size="small"
                    loading={loading}
                    columns={previewColumns}
                    dataSource={group.entries}
                    pagination={{ pageSize: 12, showSizeChanger: true, showTotal: (total) => `共 ${total} 条` }}
                    scroll={{ x: 900 }}
                    expandable={{
                      expandedRowRender: (entry) => {
                        const rows = rowsByEntry.get(entry.entry_id) ?? [];
                        if (!rows.length) {
                          return <Text type="secondary">没有预览明细。</Text>;
                        }
                        return (
                          <Space direction="vertical" size={2} style={{ width: "100%" }}>
                            {rows.map((row) => (
                              <Text
                                key={`${row.file_id}-${row.original_path}`}
                                type="secondary"
                                style={{ fontSize: 12 }}
                              >
                                [{CATEGORY_LABELS[row.category] ?? row.category}] {basename(row.original_path)} →{" "}
                                {row.new_name || "-"}
                                {row.messages.length ? `（${row.messages.join("；")}）` : ""}
                              </Text>
                            ))}
                          </Space>
                        );
                      },
                    }}
                    locale={{ emptyText: <Empty description="没有预览结果" /> }}
                  />
                ),
              };
            })}
            />
          </>
        )}
          </>
        ) : (
          <div>
            {previewEntries.length === 0 || previewTree.total === 0 ? (
              <Empty description="本页还没有条目，请先在「匹配作品」页勾选作品并点「下一步：带出」" />
            ) : (
              <>
                <div
                  style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    gap: 10,
                    flexWrap: "wrap",
                    padding: "7px 12px",
                    marginBottom: 8,
                    borderRadius: 8,
                    background: "var(--ani-subtle)",
                    border: "1px solid var(--ani-border)",
                  }}
                >
                  <Checkbox
                    checked={
                      previewTree.selectableEntryIds.length > 0 &&
                      treeSelectedEntryCount === previewTree.selectableEntryIds.length
                    }
                    indeterminate={
                      treeSelectedEntryCount > 0 &&
                      treeSelectedEntryCount < previewTree.selectableEntryIds.length
                    }
                    disabled={previewTree.selectableEntryIds.length === 0}
                    onChange={(event) =>
                      toggleMany(previewTree.selectableEntryIds, event.target.checked)
                    }
                  >
                    <Text strong style={{ fontSize: 13 }}>
                      全选目录树
                    </Text>
                    <Text type="secondary" style={{ marginLeft: 8, fontSize: 12 }}>
                      已选 {treeSelectedEntryCount} / {previewTree.selectableEntryIds.length} 个条目
                      （共 {previewTree.total} 个文件）
                    </Text>
                  </Checkbox>
                  <Space size={6}>
                    <Button size="small" onClick={() => setExpandedKeys(previewTree.folderKeys)}>
                      全部展开
                    </Button>
                    <Button size="small" onClick={() => setExpandedKeys([])}>
                      全部收起
                    </Button>
                  </Space>
                </div>
                <Tree
                  className="preview-tree"
                  checkable
                  checkedKeys={treeCheckedKeys}
                  onCheck={(_, info) => {
                    const ids = previewTree.nodeEntryIds.get(String(info.node.key)) ?? [];
                    if (ids.length > 0) {
                      toggleMany(ids, info.checked);
                    }
                  }}
                  treeData={previewTree.treeData}
                  expandedKeys={expandedKeys}
                  onExpand={(keys) => setExpandedKeys(keys as string[])}
                  height={620}
                  selectable={false}
                  blockNode
                  showLine
                />
              </>
            )}
          </div>
        )}
        {queue && queue.counts.done > 0 && (
          <Alert
            type="success"
            showIcon
            style={{ marginTop: 12 }}
            message={`已完成 ${queue.counts.done} 个条目，已移出本页清单`}
            description="需要回退时，到下面的「执行记录」里点「撤销」。"
          />
        )}
      </Card>

      {progress && (
        <Card
          id="sec-progress"
          data-section
          title={
            <Space>
              <span>执行进度</span>
              <Tag color={OPERATION_STATUS_TAGS[progress.status]?.color}>
                {OPERATION_STATUS_TAGS[progress.status]?.label ?? progress.status}
              </Tag>
            </Space>
          }
          extra={
            <Space wrap>
              {progress.status === "running" && (
                <Button
                  size="small"
                  icon={<PauseCircleOutlined />}
                  loading={undoing === progress.operation_id}
                  onClick={() => handlePause(progress.operation_id)}
                >
                  暂停
                </Button>
              )}
              {progress.status === "paused" && (
                <Button
                  size="small"
                  loading={undoing === progress.operation_id}
                  onClick={() => handleContinue(progress.operation_id)}
                >
                  继续
                </Button>
              )}
              {(progress.status === "running" || progress.status === "paused") && (
                <Button
                  size="small"
                  danger
                  loading={undoing === progress.operation_id}
                  onClick={() => handleCancel(progress.operation_id)}
                >
                  取消
                </Button>
              )}
              {progress.status === "conflict" && (
                <Button
                  size="small"
                  type="primary"
                  onClick={() => openConflicts(progress.operation_id)}
                >
                  处理冲突（{progress.conflict}）
                </Button>
              )}
              {["interrupted", "partial", "conflict"].includes(progress.status) && (
                <Button
                  size="small"
                  danger
                  loading={undoing === progress.operation_id}
                  onClick={() => handleUndo(progress.operation_id)}
                >
                  撤销
                </Button>
              )}
              {["interrupted", "partial"].includes(progress.status) && (
                <Button
                  size="small"
                  loading={undoing === progress.operation_id}
                  onClick={() => handleResume(progress.operation_id)}
                >
                  续跑
                </Button>
              )}
              {!ACTIVE_STATUSES.includes(progress.status) && (
                <Button size="small" type="link" onClick={() => setProgress(null)}>
                  收起
                </Button>
              )}
            </Space>
          }
        >
          <Space direction="vertical" size={12} style={{ width: "100%" }}>
            <div>
              <Space size={8} style={{ marginBottom: 4 }}>
                <Text strong style={{ fontSize: 13 }}>
                  文件整理进度（{progress.summary?.transfer_mode === "hardlink" ? "硬链接" : "移动"}）
                </Text>
                <Tag color={OPERATION_STATUS_TAGS[progress.status]?.color} style={{ marginInlineEnd: 0 }}>
                  {OPERATION_STATUS_TAGS[progress.status]?.label ?? progress.status}
                </Tag>
              </Space>
              <Progress
                percent={
                  progress.total > 0 ? Math.round((progress.processed / progress.total) * 100) : 0
                }
                status={
                  progress.failed > 0 || progress.conflict > 0
                    ? "exception"
                    : progress.status === "done"
                      ? "success"
                      : ACTIVE_STATUSES.includes(progress.status)
                        ? "active"
                        : "normal"
                }
              />
              <Space wrap size={16}>
                <Text>
                  已完成 {progress.processed} / {progress.total}
                </Text>
                <Text type="secondary">
                  成功 {progress.done} · 跳过 {progress.skipped} · 失败 {progress.failed} · 冲突{" "}
                  {progress.conflict}
                  {progress.merged > 0 ? ` · 合并 ${progress.merged}` : ""}
                </Text>
                <Text type="secondary">
                  第 {progress.batch_index} / 共 {progress.batch_count} 批
                </Text>
              </Space>
              <div>
                <Text type="secondary" ellipsis style={{ maxWidth: "100%" }}>
                  当前文件：{progress.current_item || "—"}
                </Text>
              </div>
            </div>

            {(() => {
              const sp = progress.summary?.scrape_progress;
              const sr = progress.summary?.scrape;
              if (!sp && !sr) return null;
              const status = sp?.status ?? (sr && sr.failed > 0 && sr.works_scraped === 0 ? "failed" : "done");
              const totalWorks = sp?.total_works ?? sr?.works_scraped ?? 0;
              const doneWorks = sp?.done_works ?? sr?.works_scraped ?? 0;
              const totalSteps = sp?.total_steps ?? 0;
              const doneSteps = sp?.done_steps ?? 0;
              const nfoWritten = sp ? sp.nfo_written : (sr?.nfo_written ?? 0);
              const imagesDownloaded = sp ? sp.images_downloaded : (sr?.images_downloaded ?? 0);
              const skippedCount = sp ? sp.skipped : (sr?.skipped ?? 0);
              const failedCount = sp ? sp.failed : (sr?.failed ?? 0);
              const percent =
                status === "pending"
                  ? 0
                  : status === "done" || status === "skipped"
                    ? 100
                    : totalSteps > 0
                      ? Math.min(99, Math.round((doneSteps / totalSteps) * 100))
                      : 0;
              const barStatus =
                status === "failed" || failedCount > 0
                  ? "exception"
                  : status === "done"
                    ? "success"
                    : status === "running"
                      ? "active"
                      : "normal";
              const tagMeta =
                status === "pending"
                  ? { color: "default", label: "等待中" }
                  : status === "running"
                    ? { color: "processing", label: "刮削中" }
                    : status === "failed"
                      ? { color: "red", label: "刮削失败" }
                      : status === "skipped"
                        ? { color: "default", label: "无需刮削" }
                        : failedCount > 0
                          ? { color: "orange", label: "部分失败" }
                          : { color: "purple", label: "刮削完成" };
              const errors = sr?.errors ?? [];
              return (
                <div
                  style={{
                    paddingTop: 10,
                    borderTop: "1px dashed var(--ani-border)",
                  }}
                >
                  <Space size={8} style={{ marginBottom: 4 }}>
                    <Text strong style={{ fontSize: 13 }}>
                      刮削进度（NFO / 海报 / 背景图 / 剧照）
                    </Text>
                    <Tag color={tagMeta.color} style={{ marginInlineEnd: 0 }}>
                      {tagMeta.label}
                    </Tag>
                  </Space>
                  <Progress
                    percent={percent}
                    status={barStatus}
                    strokeColor={status === "running" ? "#7c3aed" : undefined}
                  />
                  <Space wrap size={16}>
                    {status === "pending" ? (
                      <Text type="secondary">等待文件整理完成后自动开始刮削</Text>
                    ) : (
                      <>
                        <Text>
                          已完成作品 {doneWorks} / {totalWorks}
                        </Text>
                        <Text type="secondary">
                          NFO {nfoWritten} · 图片 {imagesDownloaded} · 跳过 {skippedCount} · 失败{" "}
                          {failedCount}
                        </Text>
                        {totalSteps > 0 && (
                          <Text type="secondary">
                            进度 {doneSteps} / {totalSteps}
                          </Text>
                        )}
                      </>
                    )}
                  </Space>
                  {(sp?.current_work || sp?.current_item) && (
                    <div>
                      <Text type="secondary" ellipsis style={{ maxWidth: "100%" }}>
                        当前刮削：
                        {sp.current_work && sp.current_item && !sp.current_item.includes(sp.current_work)
                          ? `${sp.current_work} · ${sp.current_item}`
                          : sp.current_item || sp.current_work}
                      </Text>
                    </div>
                  )}
                  {errors.length > 0 && status !== "running" && (
                    <Alert
                      type="warning"
                      showIcon
                      style={{ marginTop: 8 }}
                      message={`刮削有 ${failedCount} 项失败`}
                      description={errors.slice(0, 3).join("；")}
                    />
                  )}
                </div>
              );
            })()}
            {progress.summary?.resolution && !ACTIVE_STATUSES.includes(progress.status) && (
              <Alert
                type={progress.status === "conflict" ? "warning" : "success"}
                showIcon
                message="冲突处理结果"
                description={`${statsText(progress.summary.resolution)} · 源目录还剩 ${
                  progress.summary.remaining_source ?? 0
                } 个文件`}
              />
            )}
            {!ACTIVE_STATUSES.includes(progress.status) &&
              ["done", "partial", "conflict", "cancelled", "interrupted"].includes(
                progress.status,
              ) && (
                <Alert
                  type={progress.status === "done" ? "success" : "warning"}
                  showIcon
                  message="执行结束，默认不会自动重扫"
                  description="需要确认文件现状时点「核对当前清单」；需要重新读取目录、发现新文件时点「完整重扫」。失败、合并 / 覆盖、取消后系统已经自动核对过一次。"
                  action={
                    <Space direction="vertical">
                      <Button size="small" onClick={() => void recheckAfterExecute()}>
                        核对当前清单
                      </Button>
                      <Button size="small" onClick={() => void onGoScan()}>
                        完整重扫（去扫描页）
                      </Button>
                    </Space>
                  }
                />
              )}
          </Space>
        </Card>
      )}

      <Card
        id="sec-history"
        data-section
        title="执行记录"
        extra={
          <Space>
            <Text type="secondary">每次执行都会留痕，可撤销</Text>
            <Button size="small" onClick={loadHistory}>
              刷新
            </Button>
          </Space>
        }
      >
        {history.length === 0 ? (
          <Empty description="还没有执行记录" />
        ) : (
          <Table
            rowKey="id"
            size="small"
            pagination={false}
            dataSource={history}
            columns={historyColumns(
              undoing,
              handleUndo,
              handleResume,
              handlePause,
              handleContinue,
              handleCancel,
              (id) => void openConflicts(id),
              (id) => void handleScrape(id),
            )}
            expandable={{
              expandedRowRender: (record) => {
                const items = historyItems[record.id];
                if (!items || items === "loading") {
                  return <Text type="secondary">读取明细中…</Text>;
                }
                if (!items.length) {
                  return <Text type="secondary">这条记录没有明细</Text>;
                }
                return (
                  <Table<ExecuteRow>
                    size="small"
                    pagination={false}
                    rowKey={(row) => `${row.seq ?? ""}-${row.original_path}`}
                    dataSource={items}
                    columns={[
                      { title: "文件", dataIndex: "original_path", ellipsis: true },
                      {
                        title: "结果",
                        dataIndex: "status",
                        width: 80,
                        render: (value: string) => <Tag>{value}</Tag>,
                      },
                      {
                        title: "选择",
                        dataIndex: "choice",
                        width: 90,
                        render: (value?: string) => value || "-",
                      },
                      {
                        title: "决策来源",
                        dataIndex: "decision_source",
                        width: 140,
                        render: (value: string, row) => (
                          <Space size={2} wrap>
                            <Tag
                              color={
                                value === "human" ? "blue" : value === "ai" ? "purple" : undefined
                              }
                            >
                              {DECISION_SOURCE_LABELS[value || ""] || "未知"}
                            </Tag>
                            {row.rule_id ? (
                              <Text type="secondary" style={{ fontSize: 11 }}>
                                {row.rule_id}
                              </Text>
                            ) : null}
                          </Space>
                        ),
                      },
                      {
                        title: "决策时间",
                        dataIndex: "decided_at",
                        width: 170,
                        render: (value?: string) =>
                          value
                            ? new Date(value).toLocaleString("zh-CN", { hour12: false })
                            : "-",
                      },
                    ]}
                  />
                );
              },
              onExpand: (expanded, record) => {
                if (expanded) void loadHistoryItems(record.id);
              },
            }}
            scroll={{ x: 900 }}
          />
        )}
      </Card>

      <Modal
        title="另存为新预设"
        open={saveAsOpen}
        onCancel={() => setSaveAsOpen(false)}
        onOk={handleSaveAs}
        okText="保存"
      >
        <Input
          value={saveAsName}
          onChange={(event) => setSaveAsName(event.target.value)}
          placeholder="新预设名称"
          onPressEnter={handleSaveAs}
        />
      </Modal>

      <ConflictModal
        operationId={conflictOpId}
        onClose={closeConflicts}
        onResolved={handleConflictResolved}
      />

      <AutoExecuteModal
        open={autoOpen}
        scan={scan}
        draft={draft}
        selectedEntries={selectedPreviewEntries}
        onClose={closeAutoExecute}
        onGoMatch={onGoMatch}
        onGoSettings={onGoSettings}
        onStarted={handleAutoExecuteStarted}
      />

      <input
        ref={importRef}
        type="file"
        accept="application/json"
        style={{ display: "none" }}
        onChange={(event) => {
          const file = event.target.files?.[0];
          if (file) handleImport(file);
          event.target.value = "";
        }}
      />
    </Space>
    </PageSections>
  );
}
