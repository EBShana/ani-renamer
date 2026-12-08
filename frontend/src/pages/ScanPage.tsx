import { useEffect, useMemo, useState } from "react";
import {
  Alert,
  Button,
  Card,
  Checkbox,
  Collapse,
  Empty,
  Input,
  List,
  Modal,
  Select,
  Space,
  Table,
  Tag,
  Tooltip,
  Typography,
  message,
} from "antd";
import {
  LinkOutlined,
  PlayCircleOutlined,
  RobotOutlined,
  ThunderboltOutlined,
} from "@ant-design/icons";
import type { ColumnsType } from "antd/es/table";
import { api } from "../api";
import BatchMatchModal from "../components/BatchMatchModal";
import AiIdentifyModal from "../components/scan/AiIdentifyModal";
import DirectoryGroupsCard from "../components/scan/DirectoryGroupsCard";
import ScanHistoryModal from "../components/scan/ScanHistoryModal";
import type {
  AiIdentifySuggestion,
  AiMatchSuggestion,
  AiStatus,
  Category,
  DirectoryGroup,
  MatchCandidate,
  MatchGroup,
  MergeInfo,
  NamingPreset,
  QueueEntry,
  QueueView,
  RescanCheck,
  ScanPayload,
  WorkflowPreset,
} from "../types";
import { CATEGORY_LABELS } from "../types";
import ListFilterBar, { EMPTY_FILTER, entryMatches, type ListFilterValue } from "../listFilters";
import PresetBar from "../components/PresetBar";
import PageSections from "../components/SectionNav";

const { Text } = Typography;

const KIND_META: Record<string, { label: string; color: string }> = {
  episode: { label: "剧集", color: "blue" },
  special: { label: "特典", color: "purple" },
  movie: { label: "剧场版", color: "gold" },
  unknown: { label: "未识别", color: "red" },
  asset: { label: "-", color: "default" },
};

const CATEGORY_COLORS: Record<Category, string> = {
  video: "geekblue",
  subtitle: "cyan",
  audio: "green",
  image: "orange",
  archive: "magenta",
  other: "default",
  folder: "gold",
};

interface Props {
  scan: ScanPayload | null;
  queue: QueueView | null;
  onScan: (payload: ScanPayload | null) => void;
  onNext: () => void;
  onStartAutoFlow: (groupIds: string[]) => void;
  autoFlowRunning?: boolean;
  reloadQueue: () => Promise<void>;
  workflowPresets: WorkflowPreset[];
  workflowPresetId: string | null;
  onWorkflowPresetChange: (presetId: string) => void;
  namingPresets: NamingPreset[];
  namingPresetId: string | null;
  onNamingPresetChange: (presetId: string) => void;
  reloadWorkflowPresets: (selectId?: string) => Promise<WorkflowPreset[]>;
  settingsVersion: number;
  onSettingsChanged: () => void;
}

export default function ScanPage({
  scan,
  queue,
  onScan,
  onNext,
  onStartAutoFlow,
  autoFlowRunning = false,
  reloadQueue,
  workflowPresets,
  workflowPresetId,
  onWorkflowPresetChange,
  namingPresets,
  namingPresetId,
  onNamingPresetChange,
  reloadWorkflowPresets,
  settingsVersion,
  onSettingsChanged,
}: Props) {
  const [groups, setGroups] = useState<DirectoryGroup[]>([]);
  const [checked, setChecked] = useState<string[]>([]);
  const [moving, setMoving] = useState(false);
  const [mediaRoot, setMediaRoot] = useState("");
  const [selected, setSelected] = useState<string[]>([]);
  const [groupErrors, setGroupErrors] = useState<string[]>([]);
  const [loadError, setLoadError] = useState("");
  const [scanning, setScanning] = useState(false);
  const [filters, setFilters] = useState<ListFilterValue>(EMPTY_FILTER);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [groupsLocked, setGroupsLocked] = useState(false);
  const [checking, setChecking] = useState(false);
  const [fullRescanning, setFullRescanning] = useState(false);
  const [lastCheck, setLastCheck] = useState<RescanCheck | null>(null);
  const [aiStatus, setAiStatus] = useState<AiStatus | null>(null);
  const [aiOpen, setAiOpen] = useState(false);
  const [aiLoading, setAiLoading] = useState(false);
  const [aiSuggestions, setAiSuggestions] = useState<AiIdentifySuggestion[]>([]);
  const [aiNote, setAiNote] = useState("");
  // 扫描结果分组：默认按匹配到的作品，也可以按文件所在目录
  const [groupBy, setGroupBy] = useState<"work" | "directory">("work");
  // 手动匹配：直接复用匹配页的搜索 / AI 建议 / 套用接口，不在扫描页另写规则
  const [matchEntry, setMatchEntry] = useState<QueueEntry | null>(null);
  const [matchQuery, setMatchQuery] = useState("");
  const [matchSource, setMatchSource] = useState<"tmdb" | "bangumi">("tmdb");
  const [matchCandidates, setMatchCandidates] = useState<MatchCandidate[]>([]);
  const [matchFallback, setMatchFallback] = useState<MatchCandidate[]>([]);
  const [matchSearching, setMatchSearching] = useState(false);
  const [matchApplying, setMatchApplying] = useState("");
  const [matchAiLoading, setMatchAiLoading] = useState(false);
  const [matchAiHint, setMatchAiHint] = useState<{
    query: string;
    title?: string;
    year?: number | null;
    confidence?: string;
    reason?: string;
    from: string;
  } | null>(null);
  const [matchAiNote, setMatchAiNote] = useState("");
  const [batchOpen, setBatchOpen] = useState(false);
  const [lastMerge, setLastMerge] = useState<MergeInfo | null>(null);

  const loadGroups = async (keepSelection = true) => {
    try {
      const result = await api.checkGroups();
      setGroups(result.groups);
      setMediaRoot(result.media_root);
      setGroupErrors(result.errors);
      setGroupsLocked(Boolean(result.locked));
      setLoadError("");
      setSelected((current) => {
        const valid = result.groups.map((item) => item.id);
        if (!keepSelection || current.length === 0) return valid;
        const kept = current.filter((id) => valid.includes(id));
        return kept.length > 0 ? kept : valid;
      });
    } catch (error) {
      setLoadError((error as Error).message);
    }
  };

  useEffect(() => {
    void loadGroups(false);
    api.aiStatus().then(setAiStatus).catch(() => setAiStatus(null));
  }, []);

  const runScan = async () => {
    if (!selected.length) {
      message.warning("请先勾选至少一个目录组");
      return;
    }
    setScanning(true);
    try {
      const result = await api.scan(selected);
      onScan(result);
      const stats = result.stats;
      message.success(`扫描完成：${stats.total} 个文件，未识别 ${stats.unknown} 个`);
    } catch (error) {
      message.error(`扫描失败：${(error as Error).message}`);
    } finally {
      setScanning(false);
    }
  };

  useEffect(() => {
    setLastCheck(scan?.last_check ?? null);
  }, [scan?.scan_id, scan?.last_check?.checked_at]);

  useEffect(() => {
    setChecked(scan?.selections?.scan ?? []);
  }, [scan?.scan_id]);

  const runRecheck = async () => {
    if (!scan) return;
    setChecking(true);
    try {
      const result = await api.recheck(scan.scan_id);
      setLastCheck(result.check);
      const fresh = await api.getScan(scan.scan_id);
      onScan(fresh);
      message.success(
        `核对完成：还在 ${result.check.ok} 个，已移动 ${result.check.moved} 个，缺失 ${result.check.missing} 个`,
      );
    } catch (error) {
      message.error(`核对失败：${(error as Error).message}`);
    } finally {
      setChecking(false);
    }
  };

  const runFullRescan = async () => {
    if (!scan) return;
    setFullRescanning(true);
    try {
      const groupIds = (scan.groups ?? []).map((item) => item.id);
      const result = await api.rescan(scan.scan_id, groupIds);
      setLastCheck(null);
      setChecked([]);
      onScan(result);
      message.success(`完整重扫完成：${result.stats.total} 个文件，清单已回到扫描页`);
    } catch (error) {
      message.error(`完整重扫失败：${(error as Error).message}`);
    } finally {
      setFullRescanning(false);
    }
  };

  const runAiIdentify = async () => {
    if (!scan) return;
    setAiLoading(true);
    try {
      const result = await api.aiIdentifySuggest({
        scan_id: scan.scan_id,
        limit: aiStatus?.batch_limit,
      });
      setAiSuggestions(result.suggestions);
      setAiNote(result.message);
      setAiOpen(true);
      if (!result.suggestions.length) {
        message.info(result.message || "AI 没有给出建议");
      }
    } catch (error) {
      message.error(`AI 辅助识别失败：${(error as Error).message}`);
    } finally {
      setAiLoading(false);
    }
  };

  const handleAiIdentifyApplied = async () => {
    if (!scan) return;
    const fresh = await api.getScan(scan.scan_id);
    onScan(fresh);
  };

  const openManualMatch = (entry: QueueEntry) => {
    setMatchEntry(entry);
    const fallback = entry.filename.replace(/\.[^.]+$/, "");
    const keyword = entry.work_id && entry.title ? entry.title : fallback;
    setMatchQuery(keyword);
    setMatchSource("tmdb");
    setMatchCandidates([]);
    setMatchFallback([]);
    setMatchAiHint(null);
    setMatchAiNote("");
    if (keyword.trim()) void runManualSearch(keyword, "tmdb", entry);
  };

  const runManualSearch = async (
    text?: string,
    target: "tmdb" | "bangumi" = matchSource,
    entryOverride?: QueueEntry,
  ) => {
    if (!scan) return;
    const entry = entryOverride ?? matchEntry;
    if (!entry) return;
    const keyword = (text ?? matchQuery).trim();
    if (!keyword) {
      message.warning("请填写要搜索的作品名");
      return;
    }
    setMatchSearching(true);
    try {
      const result = await api.matchSearch({
        scan_id: scan.scan_id,
        group_id: entry.work_id ?? undefined,
        query: keyword,
        source: target,
      });
      setMatchCandidates(result.candidates);
      setMatchFallback(result.fallback ?? []);
      if (!result.candidates.length) {
        if (result.fallback?.length) {
          message.info("TMDB 没有结果，下面是 Bangumi 的备用候选，可以点「用该名称搜 TMDB」再试一次");
        } else {
          message.info("没有找到候选，换个关键词或数据源再试");
        }
      }
    } catch (error) {
      message.error(`搜索失败：${(error as Error).message}`);
    } finally {
      setMatchSearching(false);
    }
  };

  const runManualAi = async () => {
    if (!scan || !matchEntry) return;
    if (!aiStatus?.configured) {
      message.warning(aiStatus?.message || "AI 还没配置好");
      return;
    }
    setMatchAiLoading(true);
    setMatchAiHint(null);
    setMatchAiNote("");
    try {
      if (matchEntry.work_id) {
        // 已归属的作品：复用匹配页的 AI 匹配建议，只取当前这一组
        const result = await api.aiMatchSuggest({
          scan_id: scan.scan_id,
          include_matched: true,
          limit: aiStatus.batch_limit,
        });
        const suggestion: AiMatchSuggestion | undefined = result.suggestions.find(
          (item) => item.group_id === matchEntry.work_id,
        );
        if (!suggestion) {
          setMatchAiNote(result.message || "AI 这次没有给出这部作品的建议，请手动输入关键词搜索。");
          return;
        }
        setMatchAiHint({
          query: suggestion.query,
          title: suggestion.title,
          year: suggestion.year,
          confidence: suggestion.confidence,
          reason: suggestion.reason,
          from: suggestion.media_type === "movie" ? "AI 建议（电影）" : "AI 建议（剧集）",
        });
        setMatchQuery(suggestion.query);
        await runManualSearch(suggestion.query, "tmdb", matchEntry);
      } else {
        // 未归属的条目：复用扫描页已有的 AI 识别建议，只取当前这个文件
        const result = await api.aiIdentifySuggest({
          scan_id: scan.scan_id,
          group_id: matchEntry.group_id,
          limit: aiStatus.batch_limit,
        });
        const wanted = new Set(matchEntry.file_ids);
        const suggestion = result.suggestions.find((item) => wanted.has(item.file_id));
        if (!suggestion) {
          setMatchAiNote(result.message || "AI 这次没有给出这个条目的建议，请手动输入关键词搜索。");
          return;
        }
        setMatchAiHint({
          query: suggestion.title,
          title: suggestion.title,
          year: suggestion.year,
          confidence: suggestion.confidence,
          reason: suggestion.reason,
          from: "AI 识别建议",
        });
        setMatchQuery(suggestion.title);
        await runManualSearch(suggestion.title, "tmdb", matchEntry);
      }
    } catch (error) {
      message.error(`AI 辅助失败：${(error as Error).message}`);
    } finally {
      setMatchAiLoading(false);
    }
  };

  const applyManualMatch = async (candidate: MatchCandidate) => {
    if (!scan || !matchEntry) return;
    setMatchApplying(String(candidate.id));
    try {
      let workId = matchEntry.work_id ?? "";
      if (!workId) {
        // 未归属条目：先按现有指派接口建立归属，再走同一套匹配写回
        await api.identifyAssign({
          scan_id: scan.scan_id,
          file_ids: matchEntry.file_ids,
          title: candidate.name,
          year: candidate.year,
        });
        const freshQueue = await api.queue(scan.scan_id);
        const freshEntry = freshQueue.entries.find(
          (item) => item.entry_id === matchEntry.entry_id,
        );
        workId = freshEntry?.work_id ?? "";
        if (!workId) throw new Error("指派后没有找到作品，请重试");
      }
      const result = await api.matchApply({
        scan_id: scan.scan_id,
        group_id: workId,
        tmdb_id: candidate.id,
        media_type: candidate.media_type,
      });
      const fresh = await api.getScan(scan.scan_id);
      onScan(fresh);
      await reloadQueue();
      setMatchEntry(null);
      if (result.merged?.length) setLastMerge(result.merged[result.merged.length - 1]);
      message.success(`已改匹配为「${result.meta.name}」，更新 ${result.updated} 个文件`);
      if (result.missing.length) {
        message.warning(
          `有 ${result.missing.length} 集未在 TMDB 中找到（${result.missing.slice(0, 6).join("、")}）`,
        );
      }
      const matchedGroup = result.groups.find((item) => item.group_id === workId);
      if (matchedGroup?.season_pending) {
        message.info(
          `TMDB 有 ${matchedGroup.season_options?.length ?? 0} 个正式季，请到「匹配作品」页确认季号后再预览`,
        );
      }
    } catch (error) {
      message.error(`匹配失败：${(error as Error).message}`);
    } finally {
      setMatchApplying("");
    }
  };

  const handleBatchChanged = async (groups: MatchGroup[], merged: MergeInfo[]) => {
    void groups;
    if (merged.length) setLastMerge(merged[merged.length - 1]);
    if (!scan) return;
    const fresh = await api.getScan(scan.scan_id);
    onScan(fresh);
    await reloadQueue();
  };

  const undoMerge = async (mergeId: string) => {
    if (!scan) return;
    try {
      await api.matchMergeUndo({ scan_id: scan.scan_id, merge_id: mergeId });
      const fresh = await api.getScan(scan.scan_id);
      onScan(fresh);
      await reloadQueue();
      setLastMerge(null);
      message.success("已撤销合并，恢复成合并前的作品组");
    } catch (error) {
      message.error(`撤销合并失败：${(error as Error).message}`);
    }
  };

  const fileMap = useMemo(
    () => new Map((scan?.files ?? []).map((file) => [file.id, file])),
    [scan],
  );

  const unassignedCount = useMemo(
    () =>
      (scan?.files ?? []).filter(
        (file) =>
          file.category === "video" && !file.identify?.work_id && !file.identify?.ignored,
      ).length,
    [scan],
  );

  const checkedSet = useMemo(() => new Set(checked), [checked]);
  const selectionDep = filters.selection !== "all" ? checkedSet : null;

  const scanEntries = useMemo(() => {
    const entries = (queue?.entries ?? []).filter((entry) => entry.stage === "scan");
    return entries.filter((entry) =>
      entryMatches(entry, filters, {
        file: fileMap.get(entry.file_ids[0] ?? ""),
        selected: selectionDep ? selectionDep.has(entry.entry_id) : false,
      }),
    );
  }, [queue, filters, selectionDep, fileMap]);

  const filteredChecked = useMemo(
    () => scanEntries.filter((entry) => checkedSet.has(entry.entry_id)).length,
    [scanEntries, checkedSet],
  );
  const groupNameMap = useMemo(() => {
    const map = new Map<string, string>();
    for (const item of groups) map.set(item.id, item.name);
    for (const item of scan?.groups ?? []) {
      if (item.name) map.set(item.id, item.name);
    }
    return map;
  }, [groups, scan?.groups]);
  const groupOptions = useMemo(() => {
    const known = new Set(groups.map((group) => group.id));
    const extras: { value: string; label: string }[] = [];
    for (const entry of scanEntries) {
      const id = entry.group_id || "";
      if (id && !known.has(id)) {
        known.add(id);
        extras.push({ value: id, label: id });
      }
    }
    return groups.map((group) => ({ value: group.id, label: group.name })).concat(extras);
  }, [groups, scanEntries]);

  // 扫描页只改变展示分组，搜索、筛选、勾选状态都保持原样
  const groupedEntries = useMemo(() => {
    const buckets = new Map<string, { key: string; label: string; entries: QueueEntry[] }>();
    for (const entry of scanEntries) {
      let key: string;
      let label: string;
      if (groupBy === "work") {
        if (entry.work_id) {
          key = `work:${entry.work_id}`;
          label = `${entry.title || "未命名作品"}${entry.year ? ` (${entry.year})` : ""}`;
        } else {
          key = "work:__unassigned__";
          label = "未归属（待指派）";
        }
      } else {
        const rel = entry.rel_path.replace(/\\/g, "/").replace(/^\/+|\/+$/g, "");
        const parts = rel.split("/").filter(Boolean);
        const dir = parts.length > 1 ? parts.slice(0, -1).join("/") : "";
        key = `dir:${entry.group_id || ""}:${dir}`;
        const groupName = entry.group_id ? groupNameMap.get(entry.group_id) || "" : "";
        label = `${groupName ? `${groupName} / ` : ""}${dir || "根目录"}`;
      }
      const bucket = buckets.get(key) ?? { key, label, entries: [] };
      bucket.entries.push(entry);
      buckets.set(key, bucket);
    }
    const list = [...buckets.values()];
    if (groupBy === "directory") {
      list.sort((left, right) => left.label.localeCompare(right.label, "zh-CN"));
    } else {
      // 未归属统一放到最后，其余保持扫描时的出现顺序
      list.sort(
        (left, right) =>
          Number(left.key === "work:__unassigned__") - Number(right.key === "work:__unassigned__"),
      );
    }
    return list;
  }, [scanEntries, groupBy, groupNameMap]);

  const [openGroupKeys, setOpenGroupKeys] = useState<string[]>([]);
  const groupedKeySig = useMemo(
    () => `${groupBy}:${groupedEntries.map((item) => item.key).join("|")}`,
    [groupBy, groupedEntries],
  );
  useEffect(() => {
    setOpenGroupKeys(groupedEntries.map((item) => item.key));
  }, [groupedKeySig]);

  // 批量匹配按「作品组」去重：同一个组里勾了多行也只算一组；未归属条目另行统计
  const selectedWorkGroups = useMemo(() => {
    const counts = new Map<string, number>();
    for (const entry of scanEntries) {
      if (entry.work_id) counts.set(entry.work_id, (counts.get(entry.work_id) ?? 0) + 1);
    }
    const picked = new Map<string, QueueEntry>();
    for (const entry of scanEntries) {
      if (!checkedSet.has(entry.entry_id) || !entry.work_id || picked.has(entry.work_id)) continue;
      picked.set(entry.work_id, entry);
    }
    return [...picked.values()].map((entry) => ({
      group_id: entry.work_id as string,
      title: entry.title,
      year: entry.year,
      entry_count: counts.get(entry.work_id as string) ?? 1,
    }));
  }, [checkedSet, scanEntries]);

  const selectedUnassigned = useMemo(
    () => scanEntries.filter((entry) => checkedSet.has(entry.entry_id) && !entry.work_id).length,
    [checkedSet, scanEntries],
  );

  // 合并记录保存在扫描结果里，刷新页面后仍然可以撤销最近一次合并
  const visibleMerge = useMemo<MergeInfo | null>(() => {
    if (lastMerge) return lastMerge;
    const merges = scan?.merges ?? [];
    if (!merges.length) return null;
    const last = merges[merges.length - 1];
    return {
      id: last.id,
      primary: last.primary,
      title: last.primary_title || "",
      merged_group_ids: (last.members ?? []).map((item) => item.group_id),
      count: (last.members?.length ?? 0) + 1,
    };
  }, [lastMerge, scan]);

  const persistSelection = (ids: string[]) => {
    if (scan) void api.saveSelection(scan.scan_id, "scan", ids).catch(() => undefined);
  };

  const toggleEntry = (entryId: string, on: boolean) => {
    const next = on ? [...checked, entryId] : checked.filter((id) => id !== entryId);
    setChecked(next);
    persistSelection(next);
  };

  const toggleMany = (entryIds: string[], on: boolean) => {
    const removeSet = new Set(entryIds);
    const rest = checked.filter((id) => !removeSet.has(id));
    const next = on ? [...rest, ...entryIds] : rest;
    setChecked(next);
    persistSelection(next);
  };

  const moveNext = async () => {
    if (!scan || !checked.length) {
      message.warning("请先勾选要带出的条目");
      return;
    }
    setMoving(true);
    try {
      const count = checked.length;
      await api.queueMove(scan.scan_id, checked, "match");
      setChecked([]);
      persistSelection([]);
      await reloadQueue();
      message.success(`已带出 ${count} 个条目到「匹配作品」`);
      onNext();
    } catch (error) {
      message.error(`带出失败：${(error as Error).message}`);
    } finally {
      setMoving(false);
    }
  };

  const entryColumns: ColumnsType<QueueEntry> = [
    {
      title: "",
      width: 40,
      render: (_, record) => (
        <Checkbox
          checked={checkedSet.has(record.entry_id)}
          onChange={(event) => toggleEntry(record.entry_id, event.target.checked)}
        />
      ),
    },
    {
      title: "条目",
      render: (_, record) => (
        <div>
          <div className="preview-name">
            {record.is_folder ? "[素材文件夹] " : ""}
            {record.filename}
          </div>
          <div className="path-text">{record.rel_path}</div>
        </div>
      ),
    },
    {
      title: "类别",
      dataIndex: "category",
      width: 84,
      render: (value: Category) => (
        <Tag color={CATEGORY_COLORS[value]}>{CATEGORY_LABELS[value] ?? value}</Tag>
      ),
    },
    {
      title: "类型",
      dataIndex: "kind",
      width: 86,
      render: (value: string) => {
        if (!value || value === "asset") return <Text type="secondary">-</Text>;
        const meta = KIND_META[value] ?? KIND_META.unknown;
        return <Tag color={meta.color}>{meta.label}</Tag>;
      },
    },
    {
      title: "作品",
      render: (_, record) =>
        record.needs_assign ? (
          <Tag color="red">未归属，需在匹配页指派</Tag>
        ) : (
          record.title || <Text type="danger">未提取</Text>
        ),
    },
    {
      title: "季 / 集",
      width: 100,
      render: (_, record) =>
        record.kind === "special"
          ? "特典"
          : record.season != null && record.episode != null
            ? `S${String(record.season).padStart(2, "0")}E${String(record.episode).padStart(2, "0")}`
            : "-",
    },
    {
      title: "字幕",
      width: 84,
      render: (_, record) =>
        record.category === "video" && record.file_ids.length > 1
          ? `${record.file_ids.length - 1} 个（跟随）`
          : "-",
    },
    {
      title: "操作",
      width: 108,
      render: (_, record) =>
        record.category === "video" ? (
          <Button
            size="small"
            icon={<LinkOutlined />}
            onClick={() => openManualMatch(record)}
          >
            手动匹配
          </Button>
        ) : (
          <Text type="secondary">-</Text>
        ),
    },
  ];

  const groupNameOf = (groupId?: string) => {
    const fromScan = scan?.groups?.find((item) => item.id === groupId);
    const fromList = groups.find((item) => item.id === groupId);
    return fromScan?.name || fromList?.name || "";
  };

  return (
    <PageSections
      items={[
        { id: "sec-preset", label: "工作流预设" },
        { id: "sec-groups", label: "目录组与扫描" },
        ...(scan ? [{ id: "sec-result", label: "扫描结果" }] : []),
      ]}
      primaryAction={{
        label: "下一步",
        hint: `${checked.length}/${queue?.counts.scan ?? 0}`,
        disabled: checked.length === 0 || moving,
        loading: moving,
        onClick: () => void moveNext(),
      }}
    >
      <Space direction="vertical" size={16} style={{ width: "100%" }}>
        <div id="sec-preset" data-section>
          <PresetBar
            workflowPresets={workflowPresets}
            workflowPresetId={workflowPresetId}
            onWorkflowPresetChange={onWorkflowPresetChange}
            namingPresets={namingPresets}
            namingPresetId={namingPresetId}
            onNamingPresetChange={onNamingPresetChange}
            reloadWorkflowPresets={reloadWorkflowPresets}
            settingsVersion={settingsVersion}
            onSettingsChanged={onSettingsChanged}
          />
        </div>
        <DirectoryGroupsCard
          groups={groups}
          selected={selected}
          onSelectedChange={setSelected}
          mediaRoot={mediaRoot}
          groupsLocked={groupsLocked}
          groupErrors={groupErrors}
          loadError={loadError}
          onReloadGroups={loadGroups}
          actions={
            <Space wrap style={{ marginTop: 12 }}>
              <Button
                type="primary"
                icon={<PlayCircleOutlined />}
                loading={scanning}
                onClick={runScan}
              >
                开始扫描选中的目录组
              </Button>
              <Tooltip title="按正常流程自动推进「1. 扫描 → 2. 匹配作品 → 3. 模板与预览 → 执行与刮削」，哪步需要人工确认就停在哪一步">
                <Button
                  icon={<ThunderboltOutlined />}
                  loading={autoFlowRunning}
                  disabled={scanning || groups.length === 0 || selected.length === 0}
                  onClick={() => onStartAutoFlow(selected)}
                >
                  一键全流程
                </Button>
              </Tooltip>
              {scan && (
                <Button onClick={() => onScan(null)} disabled={scanning}>
                  清空扫描结果
                </Button>
              )}
              <Button onClick={() => setHistoryOpen(true)}>历史扫描</Button>
            </Space>
          }
        />

      {scan && (
        <Card id="sec-result" data-section>
          {scan.restored && (
            <Alert
              type="warning"
              showIcon
              style={{ marginBottom: 12 }}
              message="这是上次保存的扫描结果，可能已经过时"
              description="容器重启后从数据库恢复。文件可能已经移动或新增，建议先点「核对当前清单」；需要发现新文件时用「完整重扫」。"
              action={
                <Button size="small" loading={checking} onClick={runRecheck}>
                  核对当前清单
                </Button>
              }
            />
          )}
          <div className="ani-stat-grid">
            <div className="ani-stat-tile">
              <span className="ani-stat-label">文件总数</span>
              <span className="ani-stat-value">{scan.stats.total}</span>
            </div>
            <div className="ani-stat-tile">
              <span className="ani-stat-label">视频</span>
              <span className="ani-stat-value">{scan.stats.video}</span>
            </div>
            <div className="ani-stat-tile">
              <span className="ani-stat-label">字幕</span>
              <span className="ani-stat-value">{scan.stats.subtitle}</span>
            </div>
            <div className="ani-stat-tile">
              <span className="ani-stat-label">音频 / 图 / 压缩包</span>
              <span className="ani-stat-value">
                {scan.stats.audio + scan.stats.image + scan.stats.archive + scan.stats.other}
              </span>
            </div>
            <div className="ani-stat-tile">
              <span className="ani-stat-label">剧集</span>
              <span className="ani-stat-value">{scan.stats.episode}</span>
            </div>
            <div className="ani-stat-tile">
              <span className="ani-stat-label">特典</span>
              <span className="ani-stat-value">{scan.stats.special}</span>
            </div>
            <div className="ani-stat-tile">
              <span className="ani-stat-label">剧场版</span>
              <span className="ani-stat-value">{scan.stats.movie}</span>
            </div>
            <div className="ani-stat-tile">
              <span className="ani-stat-label">未识别</span>
              <span className={`ani-stat-value${scan.stats.unknown ? " is-warn" : ""}`}>
                {scan.stats.unknown}
              </span>
            </div>
          </div>
          <Space wrap style={{ marginBottom: 12 }}>
            <Tooltip title="只检查文件还在不在；文件缺失或需要发现新文件时用「完整重扫」">
              <Button loading={checking} onClick={runRecheck}>
                核对当前清单（轻量）
              </Button>
            </Tooltip>
            <Tooltip title="重新遍历目录组，并把清单回到扫描页">
              <Button loading={fullRescanning} onClick={runFullRescan}>
                完整重扫
              </Button>
            </Tooltip>
            <Tooltip
              title={
                !aiStatus
                  ? "AI 状态加载中"
                  : !aiStatus.configured
                    ? aiStatus.message
                    : unassignedCount === 0
                      ? "没有需要 AI 判断的未归属文件"
                      : "把未归属文件按目录打包一次发给 AI，只返回建议，确认后才生效"
              }
            >
              <Button
                loading={aiLoading}
                disabled={!aiStatus?.configured || unassignedCount === 0}
                onClick={runAiIdentify}
              >
                AI 辅助识别{unassignedCount > 0 ? `（未归属 ${unassignedCount}）` : ""}
              </Button>
            </Tooltip>
            {lastCheck && (
              <Text type="secondary" style={{ fontSize: 12 }}>
                上次核对：还在 {lastCheck.ok} · 已移动 {lastCheck.moved} · 缺失{" "}
                {lastCheck.missing} · 完成 {lastCheck.entries_done}
              </Text>
            )}
          </Space>
          {(scan.ignored_dirs?.length ?? 0) > 0 && (
            <Alert
              type="info"
              showIcon
              style={{ marginTop: 12, marginBottom: 12 }}
              message={`已跳过 ${scan.ignored_dirs?.length} 个目录（空标记文件改为移动完成后再写入）`}
              description={
                <Space direction="vertical" size={2}>
                  {scan.ignored_dirs?.map((dir, index) => (
                    <Text key={`${dir.path}-${index}`} type="secondary" className="mono" style={{ fontSize: 12 }}>
                      {groupNameOf(dir.group_id) && `[${groupNameOf(dir.group_id)}] `}
                      {dir.path}{" "}
                      {dir.reason === "marker"
                        ? "（已有 .ignore/.nomedia）"
                        : dir.reason === "ova"
                          ? "（OVA 目录，按设置跳过）"
                          : ""}
                    </Text>
                  ))}
                </Space>
              }
            />
          )}
          {scan.truncated && (
            <Alert
              type="warning"
              showIcon
              message={`已达到上限（${scan.max_files ?? 20000} 个文件），还有文件未扫描，请缩小目录范围后重新扫描。`}
              style={{ marginBottom: 12 }}
            />
          )}
          <ListFilterBar
            value={filters}
            onChange={setFilters}
            groupOptions={groupOptions}
            selectedCount={filteredChecked}
            totalCount={scanEntries.length}
            leading={
              <Space size={4}>
                <Text type="secondary">分组</Text>
                <Select
                  style={{ width: 116 }}
                  value={groupBy}
                  onChange={(value) => setGroupBy(value as "work" | "directory")}
                  options={[
                    { value: "work", label: "按作品" },
                    { value: "directory", label: "按目录" },
                  ]}
                />
                <Tooltip
                  title={
                    selectedWorkGroups.length
                      ? "把勾选到的作品组一次匹配到同一部作品，或让 AI 给出候选后逐个确认"
                      : "先在下面勾选作品组里的条目"
                  }
                >
                  <Button
                    size="small"
                    icon={<LinkOutlined />}
                    disabled={selectedWorkGroups.length === 0}
                    onClick={() => setBatchOpen(true)}
                  >
                    批量匹配{selectedWorkGroups.length ? `（${selectedWorkGroups.length} 组）` : ""}
                  </Button>
                </Tooltip>
              </Space>
            }
            extra={
              <Text type="secondary">
                总已选 {checked.length} / 留在本页 {Math.max(0, (queue?.counts.scan ?? 0) - checked.length)}
              </Text>
            }
          />
          {visibleMerge && (
            <Alert
              type="success"
              showIcon
              style={{ marginBottom: 12 }}
              message={`已自动合并 ${visibleMerge.count} 个「${visibleMerge.title}」作品组`}
              description="组标题已统一；勾选状态、未归属指派和已有季号都保留。只允许撤销最近一次合并。"
              action={
                <Button size="small" onClick={() => void undoMerge(visibleMerge.id)}>
                  撤销合并
                </Button>
              }
            />
          )}
          {scanEntries.length === 0 ? (
            <Empty
              description={
                (queue?.entries ?? []).some((entry) => entry.stage === "scan")
                  ? "没有符合筛选条件的条目，可以清空搜索和筛选再看看"
                  : "本页没有待带出的条目了，可以回到「匹配作品」页继续"
              }
            />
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
                  checked={scanEntries.length > 0 && filteredChecked === scanEntries.length}
                  indeterminate={filteredChecked > 0 && filteredChecked < scanEntries.length}
                  onChange={(event) =>
                    toggleMany(
                      scanEntries.map((entry) => entry.entry_id),
                      event.target.checked,
                    )
                  }
                >
                  <Text strong style={{ fontSize: 13 }}>
                    全选当前列表
                  </Text>
                  <Text type="secondary" style={{ marginLeft: 8, fontSize: 12 }}>
                    已选 {filteredChecked} / {scanEntries.length} 项（共 {groupedEntries.length} 组）
                  </Text>
                </Checkbox>
                <Space size={6}>
                  <Button
                    size="small"
                    type="link"
                    style={{ paddingInline: 4 }}
                    onClick={() => setOpenGroupKeys(groupedEntries.map((group) => group.key))}
                  >
                    全部展开
                  </Button>
                  <Button
                    size="small"
                    type="link"
                    style={{ paddingInline: 4 }}
                    onClick={() => setOpenGroupKeys([])}
                  >
                    全部折叠
                  </Button>
                </Space>
              </div>
              <Collapse
                activeKey={openGroupKeys}
                onChange={(keys) =>
                  setOpenGroupKeys(Array.isArray(keys) ? keys.map(String) : [String(keys)])
                }
                items={groupedEntries.map(({ key, label, entries }) => {
                  const ids = entries.map((entry) => entry.entry_id);
                  const picked = ids.filter((id) => checkedSet.has(id)).length;
                  return {
                    key,
                    label: (
                      <Space size={8} wrap>
                        <span onClick={(event) => event.stopPropagation()}>
                          <Checkbox
                            checked={ids.length > 0 && picked === ids.length}
                            indeterminate={picked > 0 && picked < ids.length}
                            onChange={(event) => toggleMany(ids, event.target.checked)}
                          />
                        </span>
                        <Text strong>{label}</Text>
                        <Tag style={{ marginInlineEnd: 0 }}>{entries.length} 项</Tag>
                        {picked > 0 && (
                          <Tag color="blue" style={{ marginInlineEnd: 0 }}>
                            已选 {picked}
                          </Tag>
                        )}
                      </Space>
                    ),
                    children: (
                      <Table
                        rowKey="entry_id"
                        size="small"
                        columns={entryColumns}
                        dataSource={entries}
                        pagination={{ pageSize: 10, showSizeChanger: true, showTotal: (total) => `共 ${total} 条` }}
                        scroll={{ x: 900 }}
                        expandable={{
                          expandedRowRender: (record) => {
                            const file = fileMap.get(record.file_ids[0] ?? "");
                            if (!file) return <Text type="secondary">素材文件夹作为一个整体移动，内部文件不单独列。</Text>;
                            return (
                              <div className="mono" style={{ whiteSpace: "pre-wrap" }}>
                                {file.warnings.length > 0 && (
                                  <Text type="warning">提示：{file.warnings.join("；")}</Text>
                                )}
                                <div style={{ marginTop: 4 }}>
                                  路径：{file.path}
                                </div>
                                <div style={{ marginTop: 4 }}>解析字段：</div>
                                {Object.entries(file.fields)
                                  .filter(([, value]) => value !== "" && value !== 0)
                                  .map(([key, value]) => (
                                    <span key={key} style={{ marginRight: 16 }}>
                                      {key}={String(value)}
                                    </span>
                                  ))}
                              </div>
                            );
                          },
                        }}
                        locale={{ emptyText: <Empty description="没有匹配的条目" /> }}
                      />
                    ),
                  };
                })}
              />
            </>
          )}
        </Card>
      )}

      <AiIdentifyModal
        open={aiOpen}
        scanId={scan?.scan_id}
        suggestions={aiSuggestions}
        note={aiNote}
        onClose={() => setAiOpen(false)}
        onApplied={handleAiIdentifyApplied}
      />

      <ScanHistoryModal
        open={historyOpen}
        onClose={() => setHistoryOpen(false)}
        onRestored={(payload) => {
          setChecked([]);
          setFilters(EMPTY_FILTER);
          onScan(payload);
        }}
      />

      {scan && (
        <BatchMatchModal
          open={batchOpen}
          scanId={scan.scan_id}
          targets={selectedWorkGroups}
          skippedUnassigned={selectedUnassigned}
          aiConfigured={Boolean(aiStatus?.configured)}
          aiMessage={aiStatus?.message}
          aiLimit={aiStatus?.batch_limit ?? 20}
          onClose={() => setBatchOpen(false)}
          onChanged={handleBatchChanged}
        />
      )}

      <Modal
        title={matchEntry ? `手动匹配：${matchEntry.filename}` : "手动匹配"}
        open={Boolean(matchEntry)}
        onCancel={() => setMatchEntry(null)}
        footer={null}
        width={760}
      >
        <Space direction="vertical" size={12} style={{ width: "100%" }}>
          <Alert
            type="info"
            showIcon
            message={
              matchEntry?.work_id
                ? "改的是整个作品组：同一作品下的所有文件会一起换成新作品的名称、季集信息和目标路径，下一次预览按新结果生成。"
                : "这个条目还没归属作品：选中候选后会先建立归属，再套用 TMDB 的季集信息。"
            }
            description="已执行过的历史记录不受影响；只影响当前扫描的后续预览与执行。"
          />
          <Space.Compact style={{ width: "100%" }}>
            <Input
              value={matchQuery}
              onChange={(event) => setMatchQuery(event.target.value)}
              onPressEnter={() => void runManualSearch()}
              placeholder="输入作品名，可改成中文 / 日文 / 英文"
            />
            <Select
              style={{ width: 112 }}
              value={matchSource}
              onChange={(value) => {
                const next = value as "tmdb" | "bangumi";
                setMatchSource(next);
                if (matchQuery.trim()) void runManualSearch(matchQuery, next);
              }}
              options={[
                { value: "tmdb", label: "TMDB" },
                { value: "bangumi", label: "Bangumi" },
              ]}
            />
            <Button type="primary" loading={matchSearching} onClick={() => void runManualSearch()}>
              搜索
            </Button>
          </Space.Compact>
          <Space wrap size={8}>
            <Tooltip
              title={
                !aiStatus
                  ? "AI 状态加载中"
                  : !aiStatus.configured
                    ? aiStatus.message
                    : matchEntry?.work_id
                      ? "按当前作品问 AI 要一个更准的搜索关键词，仍需你从候选中选择"
                      : "让 AI 先判断这个文件可能是什么作品，仍需你从候选中选择"
              }
            >
              <Button
                icon={<RobotOutlined />}
                loading={matchAiLoading}
                disabled={!aiStatus?.configured}
                onClick={() => void runManualAi()}
              >
                AI 辅助给候选
              </Button>
            </Tooltip>
            {matchAiNote && (
              <Text type="secondary" style={{ fontSize: 12 }}>
                {matchAiNote}
              </Text>
            )}
          </Space>
          {matchAiHint && (
            <Alert
              type="warning"
              showIcon
              message={
                <Space wrap size={6}>
                  <Tag color="purple">{matchAiHint.from}</Tag>
                  <Text>{matchAiHint.title || matchAiHint.query}</Text>
                  {matchAiHint.year != null && (
                    <Text type="secondary">({matchAiHint.year})</Text>
                  )}
                  {matchAiHint.confidence && <Tag>{matchAiHint.confidence}</Tag>}
                </Space>
              }
              description={
                <div>
                  {matchAiHint.reason && (
                    <div style={{ marginBottom: 6 }}>判断依据：{matchAiHint.reason}</div>
                  )}
                  <Text type="secondary">
                    AI 只给关键词，不会直接套用；请从下方候选中选择正确作品。
                  </Text>
                </div>
              }
              action={
                <Button size="small" onClick={() => void runManualSearch(matchAiHint.query, "tmdb")}>
                  用这个关键词搜索
                </Button>
              }
            />
          )}
          <List
            loading={matchSearching}
            dataSource={matchCandidates}
            locale={{ emptyText: "输入关键词后搜索，或点「AI 辅助给候选」" }}
            renderItem={(candidate) => (
              <List.Item
                actions={[
                  candidate.source === "bangumi" ? (
                    <Button
                      key="retry"
                      size="small"
                      onClick={() => {
                        setMatchQuery(candidate.name);
                        setMatchSource("tmdb");
                        void runManualSearch(candidate.name, "tmdb");
                      }}
                    >
                      用该名称搜 TMDB
                    </Button>
                  ) : (
                    <Button
                      key="use"
                      type="primary"
                      size="small"
                      icon={<LinkOutlined />}
                      loading={matchApplying === String(candidate.id)}
                      onClick={() => void applyManualMatch(candidate)}
                    >
                      使用这条
                    </Button>
                  ),
                ]}
              >
                <List.Item.Meta
                  avatar={
                    candidate.poster ? (
                      <img
                        src={candidate.poster}
                        alt=""
                        style={{ width: 54, height: 80, objectFit: "cover", borderRadius: 4 }}
                      />
                    ) : (
                      <div
                        style={{
                          width: 54,
                          height: 80,
                          borderRadius: 4,
                          background: "var(--ani-subtle)",
                          display: "flex",
                          alignItems: "center",
                          justifyContent: "center",
                          color: "var(--ani-text-tertiary)",
                          fontSize: 12,
                        }}
                      >
                        无图
                      </div>
                    )
                  }
                  title={
                    <Space wrap size={6}>
                      <span>{candidate.name || candidate.original_name}</span>
                      {candidate.year && <Tag color="blue">{candidate.year}</Tag>}
                      <Tag>{candidate.media_type === "movie" ? "电影" : "剧集"}</Tag>
                      <Text type="secondary" style={{ fontSize: 12 }}>
                        #{candidate.id}
                      </Text>
                    </Space>
                  }
                  description={
                    <div>
                      {candidate.original_name && candidate.original_name !== candidate.name && (
                        <Text type="secondary" style={{ fontSize: 12 }}>
                          {candidate.original_name}
                          <br />
                        </Text>
                      )}
                      <Text type="secondary" style={{ fontSize: 12 }}>
                        {candidate.overview || "暂无简介"}
                      </Text>
                    </div>
                  }
                />
              </List.Item>
            )}
          />
          {matchCandidates.length === 0 && matchFallback.length > 0 && (
            <div>
              <Alert
                type="info"
                showIcon
                message="TMDB 没有结果，下面是 Bangumi 的备用候选"
                description="点「用该名称搜 TMDB」会用 Bangumi 的中文名 / 日文原名再查一次 TMDB，确认后再套用 TMDB 的单集数据。"
                style={{ marginBottom: 8 }}
              />
              <List
                dataSource={matchFallback}
                renderItem={(candidate) => (
                  <List.Item
                    actions={[
                      <Button
                        key="retry"
                        size="small"
                        onClick={() => {
                          setMatchQuery(candidate.name);
                          setMatchSource("tmdb");
                          void runManualSearch(candidate.name, "tmdb");
                        }}
                      >
                        用该名称搜 TMDB
                      </Button>,
                    ]}
                  >
                    <List.Item.Meta
                      title={
                        <Space wrap size={6}>
                          <span>{candidate.name || candidate.original_name}</span>
                          {candidate.year && <Tag color="blue">{candidate.year}</Tag>}
                          <Tag color="purple">Bangumi</Tag>
                        </Space>
                      }
                      description={
                        candidate.original_name && candidate.original_name !== candidate.name
                          ? candidate.original_name
                          : "暂无原名"
                      }
                    />
                  </List.Item>
                )}
              />
            </div>
          )}
        </Space>
      </Modal>
      </Space>
    </PageSections>
  );
}
