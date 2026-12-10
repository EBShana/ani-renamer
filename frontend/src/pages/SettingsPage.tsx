import { useEffect, useMemo, useRef, useState } from "react";
import {
  Alert,
  Button,
  Card,
  Col,
  Collapse,
  Empty,
  Input,
  InputNumber,
  List,
  Modal,
  Popconfirm,
  Row,
  Select,
  Space,
  Switch,
  Table,
  Tag,
  Tooltip,
  Typography,
  message,
} from "antd";
import {
  ApiOutlined,
  CloseOutlined,
  CopyOutlined,
  DeleteOutlined,
  FolderOpenOutlined,
  PlusOutlined,
  SaveOutlined,
  StarOutlined,
} from "@ant-design/icons";
import type { ColumnsType } from "antd/es/table";
import { api } from "../api";
import PageSections from "../components/SectionNav";
import IntegrationCard from "../components/settings/IntegrationCard";
import type {
  ConfigFieldSpec,
  ConfigRepairNotice,
  ConfigSchema,
  NamingPreset,
  PatternCacheEntry,
  ProviderTestResult,
  RuleInfo,
  RuleInput,
  WorkflowPreset,
} from "../types";

const EMPTY_RULE: RuleInput = {
  name: "",
  scope: "filename",
  kind: "episode",
  priority: 0,
  regex: "",
  enabled: true,
  description: "",
  sample: "",
};

const { Text } = Typography;

const formatTime = (value?: string) => {
  if (!value) return "—";
  return value.replace("T", " ").slice(0, 19);
};

const friendlyError = (error: unknown, fallback: string) => {
  const text = error instanceof Error ? error.message : "";
  return /[\u4e00-\u9fa5]/.test(text) ? text : fallback;
};

const DIR_NAME_KEYS = ["parse.generic_dir_names", "parse.special_dir_names"];

// 归入「设置」页的系统/全局连接与本机开关（不随工作流预设变化）
const GLOBAL_PROVIDER_KEYS = new Set([
  "providers.proxy_url",
  "providers.tmdb_api_key",
  "providers.bangumi_token",
  "providers.ai_base_url",
  "providers.ai_api_key",
  "providers.ai_model",
]);
const WORKFLOW_AI_KEYS = new Set([
  "providers.ai_enabled",
  "providers.ai_batch_limit",
  "providers.ai_special_enabled",
]);
const SYSTEM_EXECUTION_KEYS = new Set([
  "execution.network_drive_mode",
  "execution.network_drive_paths",
  "execution.auto_execute_enabled",
]);
// 所有网盘与限速相关项统一收拢到「设置 → 网盘模式与限速」卡片
const THROTTLE_SETTING_ORDER = [
  "execution.scan_dir_delay_ms",
  "execution.item_delay_ms",
  "scraper.write_delay_ms",
  "scraper.write_concurrency",
  "execution.batch_size",
  "execution.batch_delay_seconds",
  "execution.retry_times",
  "execution.retry_backoff_seconds",
];
const THROTTLE_SETTING_KEYS = new Set([
  "execution.network_drive_mode",
  "execution.network_drive_paths",
  ...THROTTLE_SETTING_ORDER,
]);
// 作品根目录与季文件夹格式已移至「3. 模板与预览 → 模板编辑」，不在工作流预设页重复展示
const TEMPLATE_PAGE_NAMING_KEYS = new Set([
  "naming.show_folder_template",
  "naming.season_folder_template",
]);

const splitNetworkPaths = (value: string) =>
  value
    .replace(/\r/g, "\n")
    .split("\n")
    .map((item) => item.trim())
    .filter(Boolean);

function NetworkDrivePathsEditor({
  value,
  mediaRoot,
  onChange,
}: {
  value: string;
  mediaRoot: string;
  onChange: (next: string) => void;
}) {
  const paths = useMemo(() => splitNetworkPaths(value), [value]);
  const [draftPath, setDraftPath] = useState("");
  const [browseOpen, setBrowseOpen] = useState(false);
  const [browseInput, setBrowseInput] = useState("");
  const [browse, setBrowse] = useState<{
    root?: string;
    path: string;
    parent: string | null;
    entries: { name: string; path: string }[];
    error?: string;
  } | null>(null);

  const addPath = (raw: string) => {
    const cleaned = raw.trim();
    if (!cleaned) return;
    if (paths.includes(cleaned)) {
      message.info("这个目录已经在限速地址列表里了");
      return;
    }
    onChange([...paths, cleaned].join("\n"));
    setDraftPath("");
  };

  const removePath = (target: string) => {
    onChange(paths.filter((item) => item !== target).join("\n"));
  };

  const openBrowse = async (path?: string) => {
    try {
      const result = await api.browse(path);
      setBrowse(result);
      setBrowseInput(result.path || "");
      setBrowseOpen(true);
      if (result.error) message.warning(result.error);
    } catch (error) {
      message.error((error as Error).message);
    }
  };

  return (
    <Space direction="vertical" size={8} style={{ width: "100%" }}>
      <Space.Compact style={{ width: "100%", maxWidth: 620 }}>
        <Input
          className="mono"
          value={draftPath}
          placeholder="输入网盘挂载目录，例如 /mnt/115 或 /media/cd2"
          onChange={(event) => setDraftPath(event.target.value)}
          onPressEnter={() => addPath(draftPath)}
        />
        <Button
          icon={<FolderOpenOutlined />}
          onClick={() => void openBrowse(draftPath.trim() || mediaRoot || undefined)}
        >
          浏览
        </Button>
        <Button type="primary" icon={<PlusOutlined />} onClick={() => addPath(draftPath)}>
          添加
        </Button>
      </Space.Compact>
      {paths.length > 0 ? (
        <Space wrap size={[6, 6]}>
          {paths.map((item) => (
            <Tag
              key={item}
              closable
              color="blue"
              className="mono"
              style={{ marginInlineEnd: 0, padding: "2px 8px", fontSize: 12 }}
              onClose={(event) => {
                event.preventDefault();
                removePath(item);
              }}
            >
              {item}
            </Tag>
          ))}
        </Space>
      ) : (
        <Text type="secondary" style={{ fontSize: 12 }}>
          当前未指定地址：开启网盘模式时会对全部目录触发限速；添加地址后，仅涉及这些目录（及其子目录）的扫描、移动、重命名、刮削和撤销才会限速，本机其他目录保持全速。
        </Text>
      )}
      <Modal
        title="选择网盘限速目录"
        open={browseOpen}
        destroyOnClose
        onCancel={() => setBrowseOpen(false)}
        footer={
          <Space>
            <Button onClick={() => setBrowseOpen(false)}>取消</Button>
            <Button
              type="primary"
              disabled={!browse || !!browse.error}
              onClick={() => {
                if (browse?.path) {
                  addPath(browse.path);
                  setBrowseOpen(false);
                }
              }}
            >
              添加当前目录
            </Button>
          </Space>
        }
      >
        {browse?.error ? (
          <Alert type="error" showIcon message={browse.error} />
        ) : (
          <Space direction="vertical" size={8} style={{ width: "100%" }}>
            <Space.Compact style={{ width: "100%" }}>
              <Input
                size="small"
                className="mono"
                value={browseInput}
                placeholder="输入绝对路径按回车跳转"
                onChange={(event) => setBrowseInput(event.target.value)}
                onPressEnter={() => void openBrowse(browseInput.trim() || undefined)}
              />
              <Button size="small" onClick={() => void openBrowse(browseInput.trim() || undefined)}>
                跳转
              </Button>
            </Space.Compact>
            <Space size={6} wrap>
              <Button
                size="small"
                disabled={!browse?.parent}
                onClick={() => void openBrowse(browse?.parent ?? undefined)}
              >
                上一级
              </Button>
              <Button
                size="small"
                disabled={!browse || browse.path === (browse.root || mediaRoot)}
                onClick={() => void openBrowse(browse?.root || mediaRoot || undefined)}
              >
                根目录 ({browse?.root || mediaRoot || "/"})
              </Button>
              <Text className="mono" type="secondary" style={{ fontSize: 12 }}>
                当前：{browse?.path}
              </Text>
            </Space>
            <div style={{ maxHeight: 360, overflowY: "auto" }}>
              <List
                size="small"
                bordered
                dataSource={browse?.entries ?? []}
                locale={{ emptyText: "没有子文件夹" }}
                renderItem={(entry) => (
                  <List.Item
                    style={{ cursor: "pointer" }}
                    onClick={() => void openBrowse(entry.path)}
                  >
                    <Space>
                      <FolderOpenOutlined />
                      {entry.name}
                    </Space>
                  </List.Item>
                )}
              />
            </div>
          </Space>
        )}
      </Modal>
    </Space>
  );
}

const splitDirNames = (value: string) =>
  value.trim() ? value.split(",").map((item) => item.trim()) : [];

function DirNameEditor({
  value,
  onChange,
}: {
  value: string;
  onChange: (next: string) => void;
}) {
  const [items, setItems] = useState<string[]>(() => splitDirNames(value));
  const [active, setActive] = useState<number | null>(null);
  const itemsRef = useRef(items);
  itemsRef.current = items;

  useEffect(() => {
    const next = splitDirNames(value);
    if (next.join(",") !== itemsRef.current.join(",")) {
      setItems(next);
      setActive(null);
    }
  }, [value]);

  const emit = (next: string[]) => {
    setItems(next);
    onChange(next.join(","));
  };

  const updateItem = (index: number, text: string) => {
    // 单个块内不允许再出现逗号，避免保存时被拆成两项
    const clean = text.replace(/[，,]/g, "");
    emit(items.map((item, current) => (current === index ? clean : item)));
  };

  const appendItem = () => {
    setItems([...items, ""]);
    setActive(items.length);
    onChange([...items, ""].join(","));
  };

  const removeItem = (index: number) => {
    const next = items.filter((_, current) => current !== index);
    emit(next);
    setActive(null);
  };

  return (
    <Space wrap size={6} style={{ maxWidth: 720 }}>
      {items.map((item, index) => (
        <div
          key={index}
          className={`dir-name-chip${active === index ? " is-active" : ""}`}
          onClick={() => setActive(index)}
        >
          <Input
            size="small"
            variant="borderless"
            value={item}
            placeholder="目录名"
            style={{ width: Math.max(64, item.length * 14 + 24) }}
            onFocus={() => setActive(index)}
            onChange={(event) => updateItem(index, event.target.value)}
          />
          {active === index && (
            <Button
              type="text"
              size="small"
              aria-label="删除这一项"
              icon={<CloseOutlined />}
              onClick={(event) => {
                event.stopPropagation();
                removeItem(index);
              }}
            />
          )}
        </div>
      ))}
      <Button size="small" icon={<PlusOutlined />} onClick={appendItem}>
        新增
      </Button>
    </Space>
  );
}

interface SettingsPageProps {
  section?: "workflow" | "settings";
  workflowPresets?: WorkflowPreset[];
  workflowPresetId?: string;
  onWorkflowPresetChange?: (presetId: string) => void;
  reloadWorkflowPresets?: (selectId?: string) => Promise<WorkflowPreset[]>;
  namingPresets?: NamingPreset[];
  settingsVersion?: number;
  onSettingsChanged?: () => void;
}

export default function SettingsPage({
  section = "settings",
  workflowPresets = [],
  workflowPresetId = "",
  onWorkflowPresetChange,
  reloadWorkflowPresets,
  namingPresets = [],
  settingsVersion = 0,
  onSettingsChanged,
}: SettingsPageProps) {
  const isWorkflowTab = section === "workflow";
  const [schema, setSchema] = useState<ConfigSchema | null>(null);
  const [values, setValues] = useState<Record<string, unknown>>({});
  const [configNotices, setConfigNotices] = useState<ConfigRepairNotice[]>([]);
  const [rules, setRules] = useState<RuleInfo[]>([]);
  const [saving, setSaving] = useState(false);
  const [wfNameDraft, setWfNameDraft] = useState("");
  const [wfNamingIdDraft, setWfNamingIdDraft] = useState("");
  const [wfDiffCount, setWfDiffCount] = useState(0);
  const [wfSavingPreset, setWfSavingPreset] = useState(false);
  const [wfSaveAsOpen, setWfSaveAsOpen] = useState(false);
  const [wfSaveAsName, setWfSaveAsName] = useState("");
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<ProviderTestResult | null>(null);
  const [aiTesting, setAiTesting] = useState(false);
  const [aiTestResult, setAiTestResult] = useState<ProviderTestResult | null>(null);
  const [ruleModalOpen, setRuleModalOpen] = useState(false);
  const [editingRule, setEditingRule] = useState<RuleInfo | null>(null);
  const [ruleDraft, setRuleDraft] = useState<RuleInput>(EMPTY_RULE);
  const [ruleSaving, setRuleSaving] = useState(false);
  const [authEnabled, setAuthEnabled] = useState(false);
  const [passwordOpen, setPasswordOpen] = useState(false);
  const [passwordValue, setPasswordValue] = useState("");
  const [passwordSaving, setPasswordSaving] = useState(false);
  const [patternEntries, setPatternEntries] = useState<PatternCacheEntry[]>([]);
  const [patternLoading, setPatternLoading] = useState(false);
  const [patternToggling, setPatternToggling] = useState("");
  const [patternClearing, setPatternClearing] = useState(false);
  const [groupNames, setGroupNames] = useState<Record<string, string>>({});

  const currentWfPreset =
    workflowPresets.find((item) => item.id === workflowPresetId) ?? null;

  useEffect(() => {
    setWfNameDraft(currentWfPreset?.name ?? "");
    setWfNamingIdDraft(currentWfPreset?.naming_preset_id ?? "");
  }, [currentWfPreset?.id, currentWfPreset?.name, currentWfPreset?.naming_preset_id]);

  const refreshWfDiff = async (id: string) => {
    if (!id) {
      setWfDiffCount(0);
      return;
    }
    try {
      const diff = await api.workflowPresetSettingsDiff(id);
      setWfDiffCount(diff.changes.length);
    } catch {
      setWfDiffCount(0);
    }
  };

  useEffect(() => {
    if (!isWorkflowTab) return;
    void refreshWfDiff(workflowPresetId);
  }, [isWorkflowTab, workflowPresetId, settingsVersion]);

  const loadPatterns = async () => {
    setPatternLoading(true);
    try {
      const result = await api.aiPatterns();
      setPatternEntries(result.entries);
    } catch {
      // 缓存列表读不到不阻塞设置页其他内容
      setPatternEntries([]);
    } finally {
      setPatternLoading(false);
    }
  };

  useEffect(() => {
    Promise.all([api.configSchema(), api.config(), api.rules()])
      .then(([schemaResult, configResult, rulesResult]) => {
        setSchema(schemaResult);
        setValues(configResult.values);
        setConfigNotices(configResult.notices ?? []);
        setRules(rulesResult.rules);
      })
      .catch((error) => message.error(`读取设置失败：${(error as Error).message}`));
    api
      .authStatus()
      .then((status) => setAuthEnabled(status.enabled))
      .catch(() => setAuthEnabled(false));
    void loadPatterns();
    api
      .groups()
      .then((result) => {
        const map: Record<string, string> = {};
        for (const item of result.groups) map[item.id] = item.name;
        setGroupNames(map);
      })
      .catch(() => setGroupNames({}));
  }, []);

  // 其他页面保存或切换预设后同步最新设置值
  useEffect(() => {
    if (settingsVersion === 0) return;
    api
      .config()
      .then((configResult) => setValues(configResult.values))
      .catch(() => undefined);
  }, [settingsVersion]);

  const workflowGroups = useMemo(() => {
    if (!schema) return [];
    const byKey = new Map(schema.groups.map((item) => [item.key, item]));
    const result: { key: string; label: string; fields: ConfigFieldSpec[] }[] = [];
    for (const key of ["parse", "naming", "execution", "scraper"]) {
      const meta = byKey.get(key);
      if (!meta) continue;
      const fields = schema.fields.filter((field) => {
        if (field.group !== key) return false;
        if (
          SYSTEM_EXECUTION_KEYS.has(field.key) ||
          THROTTLE_SETTING_KEYS.has(field.key) ||
          TEMPLATE_PAGE_NAMING_KEYS.has(field.key)
        ) {
          return false;
        }
        return true;
      });
      if (fields.length) {
        result.push({
          key,
          label: key === "naming" ? "命名选项" : meta.label,
          fields,
        });
      }
    }
    const aiFields = schema.fields.filter((field) => WORKFLOW_AI_KEYS.has(field.key));
    if (aiFields.length) {
      result.push({ key: "workflow_ai", label: "AI 辅助", fields: aiFields });
    }
    return result;
  }, [schema]);

  const systemGroups = useMemo(() => {
    if (!schema) return [];
    const result: { key: string; label: string; fields: ConfigFieldSpec[] }[] = [];
    const langFields = schema.fields.filter((field) => field.group === "language");
    if (langFields.length) {
      result.push({ key: "language", label: "语言（全局）", fields: langFields });
    }
    const providerFields = schema.fields.filter((field) => GLOBAL_PROVIDER_KEYS.has(field.key));
    if (providerFields.length) {
      result.push({
        key: "providers",
        label: "元数据源、代理与 AI 凭据",
        fields: providerFields,
      });
    }
    return result;
  }, [schema]);

  const networkDriveField = useMemo(
    () => schema?.fields.find((field) => field.key === "execution.network_drive_mode") ?? null,
    [schema],
  );
  const throttleFields = useMemo(() => {
    if (!schema) return [];
    const byKey = new Map(schema.fields.map((field) => [field.key, field]));
    return THROTTLE_SETTING_ORDER.map((key) => byKey.get(key)).filter(
      (item): item is ConfigFieldSpec => Boolean(item),
    );
  }, [schema]);

  const updateValue = (key: string, value: unknown) => {
    setValues((previous) => ({ ...previous, [key]: value }));
  };

  const buildSanitizedPayload = () => {
    const payload = { ...values };
    // 目录名编辑器里可能有刚点「+」留下的空块，保存时清洗掉，只写真正的中文/英文名
    for (const key of DIR_NAME_KEYS) {
      payload[key] = String(values[key] ?? "")
        .split(",")
        .map((item) => item.trim())
        .filter(Boolean)
        .join(",");
    }
    return payload;
  };

  const handleSave = async () => {
    setSaving(true);
    try {
      const result = await api.saveConfig(buildSanitizedPayload());
      setValues(result.values);
      setConfigNotices([]);
      onSettingsChanged?.();
      if (isWorkflowTab && workflowPresetId) {
        await refreshWfDiff(workflowPresetId);
      }
      message.success(isWorkflowTab ? "当前工作流设置已保存" : "设置已保存");
    } catch (error) {
      message.error(`保存失败：${(error as Error).message}`);
    } finally {
      setSaving(false);
    }
  };

  const handleSaveWorkflowPreset = async () => {
    if (!currentWfPreset) {
      message.warning("请先选择一个工作流预设");
      return;
    }
    setWfSavingPreset(true);
    try {
      const saved = await api.saveConfig(buildSanitizedPayload());
      setValues(saved.values);
      await api.updateWorkflowPreset(currentWfPreset.id, {
        name: wfNameDraft.trim() || currentWfPreset.name,
        library_profile: currentWfPreset.library_profile,
        naming_preset_id: wfNamingIdDraft || currentWfPreset.naming_preset_id,
      });
      await reloadWorkflowPresets?.(currentWfPreset.id);
      onSettingsChanged?.();
      await refreshWfDiff(currentWfPreset.id);
      message.success("已保存当前设置并更新该工作流预设");
    } catch (error) {
      message.error(`保存预设失败：${(error as Error).message}`);
    } finally {
      setWfSavingPreset(false);
    }
  };

  const handleSaveAsWorkflowPreset = async () => {
    const name = wfSaveAsName.trim();
    if (!name) {
      message.warning("请给新工作流预设起个名字");
      return;
    }
    setWfSavingPreset(true);
    try {
      const saved = await api.saveConfig(buildSanitizedPayload());
      setValues(saved.values);
      const created = await api.createWorkflowPreset({
        name,
        library_profile: currentWfPreset?.library_profile || "jellyfin",
        naming_preset_id:
          wfNamingIdDraft || currentWfPreset?.naming_preset_id || namingPresets[0]?.id,
      });
      await reloadWorkflowPresets?.(created.id);
      onSettingsChanged?.();
      setWfSaveAsOpen(false);
      setWfSaveAsName("");
      message.success(`已另存为新工作流预设「${created.name}」`);
    } catch (error) {
      message.error(`另存失败：${(error as Error).message}`);
    } finally {
      setWfSavingPreset(false);
    }
  };

  const handleDuplicateWorkflowPreset = async () => {
    if (!currentWfPreset) return;
    try {
      const created = await api.duplicateWorkflowPreset(currentWfPreset.id);
      await reloadWorkflowPresets?.(created.id);
      message.success(`已复制工作流预设「${created.name}」`);
    } catch (error) {
      message.error(`复制失败：${(error as Error).message}`);
    }
  };

  const handleSetDefaultWorkflowPreset = async () => {
    if (!currentWfPreset) return;
    try {
      await api.setDefaultWorkflowPreset(currentWfPreset.id);
      await reloadWorkflowPresets?.(currentWfPreset.id);
      message.success("已设为默认工作流预设");
    } catch (error) {
      message.error(`设置失败：${(error as Error).message}`);
    }
  };

  const handleDeleteWorkflowPreset = () => {
    if (!currentWfPreset) return;
    Modal.confirm({
      title: `删除工作流预设「${currentWfPreset.name}」？`,
      content: "删除后无法恢复；如果它是外部联动默认工作流预设，会自动恢复为跟随全局设置。",
      okButtonProps: { danger: true },
      onOk: async () => {
        try {
          await api.deleteWorkflowPreset(currentWfPreset.id);
          await reloadWorkflowPresets?.();
          message.success("已删除工作流预设");
        } catch (error) {
          message.error(`删除失败：${(error as Error).message}`);
        }
      },
    });
  };

  const handleTest = async () => {
    setTesting(true);
    try {
      const result = await api.providerTest({
        proxy_url: String(values["providers.proxy_url"] ?? ""),
        tmdb_api_key: String(values["providers.tmdb_api_key"] ?? ""),
      });
      setTestResult(result);
    } catch (error) {
      message.error(`测试失败：${(error as Error).message}`);
    } finally {
      setTesting(false);
    }
  };

  const handleAiTest = async () => {
    setAiTesting(true);
    try {
      const result = await api.aiTest({
        ai_base_url: String(values["providers.ai_base_url"] ?? ""),
        ai_model: String(values["providers.ai_model"] ?? ""),
        ai_api_key: String(values["providers.ai_api_key"] ?? ""),
        proxy_url: String(values["providers.proxy_url"] ?? ""),
      });
      setAiTestResult(result);
    } catch (error) {
      message.error(`测试失败：${(error as Error).message}`);
    } finally {
      setAiTesting(false);
    }
  };

  const renderField = (field: ConfigFieldSpec) => {
    const value = values[field.key];
    if (DIR_NAME_KEYS.includes(field.key)) {
      return (
        <DirNameEditor
          value={String(value ?? "")}
          onChange={(next) => updateValue(field.key, next)}
        />
      );
    }
    if (field.type === "bool") {
      return <Switch checked={Boolean(value)} onChange={(checked) => updateValue(field.key, checked)} />;
    }
    if (field.type === "int") {
      return (
        <InputNumber
          style={{ width: 160 }}
          value={value as number}
          onChange={(next) => updateValue(field.key, next ?? field.default)}
        />
      );
    }
    if (field.type === "select") {
      return (
        <Select
          style={{ width: field.option_labels?.length ? 340 : 220 }}
          value={value as string}
          onChange={(next) => updateValue(field.key, next)}
          options={field.options.map((option, index) => ({
            value: option,
            label: field.option_labels?.[index] || option,
          }))}
        />
      );
    }
    if (field.type === "secret") {
      return (
        <Input.Password
          style={{ maxWidth: 420 }}
          value={(value as string) ?? ""}
          onChange={(event) => updateValue(field.key, event.target.value)}
          placeholder="未配置"
        />
      );
    }
    return (
      <Input
        style={{ maxWidth: 620 }}
        value={(value as string) ?? ""}
        onChange={(event) => updateValue(field.key, event.target.value)}
      />
    );
  };

  const toInput = (rule: RuleInfo): RuleInput => ({
    name: rule.name,
    scope: rule.scope,
    kind: rule.kind,
    priority: rule.priority,
    regex: rule.regex,
    enabled: rule.enabled,
    description: rule.description,
    sample: rule.sample,
  });

  const openCreateRule = () => {
    setEditingRule(null);
    setRuleDraft({ ...EMPTY_RULE });
    setRuleModalOpen(true);
  };

  const openEditRule = (rule: RuleInfo) => {
    setEditingRule(rule);
    setRuleDraft(toInput(rule));
    setRuleModalOpen(true);
  };

  const saveRuleDraft = async () => {
    setRuleSaving(true);
    try {
      const result = editingRule
        ? await api.updateRule(editingRule.id, ruleDraft)
        : await api.createRule(ruleDraft);
      setRules((previous) => {
        const exists = previous.some((item) => item.id === result.rule.id);
        return exists
          ? previous.map((item) => (item.id === result.rule.id ? result.rule : item))
          : [...previous, result.rule];
      });
      setRuleModalOpen(false);
      message.success("规则已保存，只对下一次扫描生效");
    } catch (error) {
      message.error(`规则保存失败：${(error as Error).message}`);
    } finally {
      setRuleSaving(false);
    }
  };

  const toggleRule = async (rule: RuleInfo, enabled: boolean) => {
    try {
      const result = await api.updateRule(rule.id, { ...toInput(rule), enabled });
      setRules((previous) => previous.map((item) => (item.id === rule.id ? result.rule : item)));
      message.success(enabled ? "规则已启用" : "规则已停用");
    } catch (error) {
      message.error(`操作失败：${(error as Error).message}`);
    }
  };

  const removeRule = async (rule: RuleInfo) => {
    try {
      await api.deleteRule(rule.id);
      setRules((previous) => previous.filter((item) => item.id !== rule.id));
      message.success("规则已删除");
    } catch (error) {
      message.error(`删除失败：${(error as Error).message}`);
    }
  };

  const restoreRules = async () => {
    try {
      const result = await api.resetRules();
      setRules(result.rules);
      message.success("内置规则已恢复默认，自定义规则保持不变");
    } catch (error) {
      message.error(`恢复失败：${(error as Error).message}`);
    }
  };

  const togglePatternEntry = async (entry: PatternCacheEntry, enabled: boolean) => {
    setPatternToggling(entry.id);
    try {
      const updated = await api.toggleAiPattern(entry.id, enabled);
      setPatternEntries((previous) =>
        previous.map((item) => (item.id === updated.id ? updated : item)),
      );
      message.success(
        enabled ? "已启用这条规律" : "已停用这条规律，同款目录也不会再自动套用",
      );
    } catch (error) {
      message.error(`操作失败：${friendlyError(error, "请稍后再试")}`);
    } finally {
      setPatternToggling("");
    }
  };

  const removePatternEntry = async (entry: PatternCacheEntry) => {
    try {
      await api.deleteAiPattern(entry.id);
      setPatternEntries((previous) => previous.filter((item) => item.id !== entry.id));
      message.success("已删除这条规律");
    } catch (error) {
      message.error(`删除失败：${friendlyError(error, "请稍后再试")}`);
    }
  };

  const clearPatternEntries = () => {
    if (!patternEntries.length) {
      message.info("当前没有可清空的命名规律");
      return;
    }
    Modal.confirm({
      title: "清空全部命名规律？",
      content: (
        <div>
          将清空 {patternEntries.length} 条规律。清空后同款目录不会再自动套用，需要重新分析才会生成新规律。
          此操作不可撤销。
        </div>
      ),
      okText: "确认清空",
      okButtonProps: { danger: true },
      cancelText: "先不清空",
      onOk: async () => {
        setPatternClearing(true);
        try {
          const result = await api.clearAiPatterns();
          setPatternEntries([]);
          message.success(`已清空 ${result.cleared} 条命名规律`);
        } catch (error) {
          message.error(`清空失败：${friendlyError(error, "请稍后再试")}`);
        } finally {
          setPatternClearing(false);
        }
      },
    });
  };

  const savePassword = async () => {
    setPasswordSaving(true);
    try {
      const result = await api.authSetPassword(passwordValue);
      setAuthEnabled(result.enabled);
      setPasswordOpen(false);
      setPasswordValue("");
      message.success("访问密码已启用，当前浏览器会保持登录约 7 天");
    } catch (error) {
      message.error(`设置失败：${(error as Error).message}`);
    } finally {
      setPasswordSaving(false);
    }
  };

  const disablePassword = async () => {
    try {
      const result = await api.authSetPassword(null);
      setAuthEnabled(result.enabled);
      message.success("访问密码已关闭，打开网页即可直接使用");
    } catch (error) {
      message.error(`关闭失败：${(error as Error).message}`);
    }
  };

  const logout = async () => {
    try {
      await api.authLogout();
    } finally {
      window.location.reload();
    }
  };

  const ruleColumns: ColumnsType<RuleInfo> = [
    { title: "名称", dataIndex: "name", width: 180 },
    { title: "作用域", dataIndex: "scope", width: 96, render: (value: string) => <Tag>{value === "filename" ? "文件名" : "目录名"}</Tag> },
    { title: "类型", dataIndex: "kind", width: 90 },
    { title: "优先级", dataIndex: "priority", width: 80 },
    {
      title: "正则",
      dataIndex: "regex",
      render: (value: string) => <div className="mono" style={{ wordBreak: "break-all", fontSize: 12 }}>{value}</div>,
    },
    { title: "示例", dataIndex: "sample", width: 200, render: (value: string) => <Text type="secondary">{value}</Text> },
    {
      title: "来源",
      dataIndex: "builtin",
      width: 90,
      render: (value: boolean) => <Tag color={value ? "blue" : "green"}>{value ? "内置" : "自定义"}</Tag>,
    },
    {
      title: "启用",
      dataIndex: "enabled",
      width: 80,
      render: (value: boolean, record) => (
        <Switch size="small" checked={value} onChange={(checked) => void toggleRule(record, checked)} />
      ),
    },
    {
      title: "操作",
      width: 140,
      render: (_, record) => (
        <Space>
          <Button size="small" onClick={() => openEditRule(record)}>
            编辑
          </Button>
          {!record.builtin && (
            <Popconfirm title="删除这条规则？" onConfirm={() => void removeRule(record)}>
              <Button size="small" danger>
                删除
              </Button>
            </Popconfirm>
          )}
        </Space>
      ),
    },
  ];

  const patternColumns: ColumnsType<PatternCacheEntry> = [
    {
      title: "同款目录标识",
      dataIndex: "fingerprint",
      width: 160,
      render: (value: string) => (
        <Tooltip title={value}>
          <Text className="mono" style={{ fontSize: 12 }}>
            {value ? `${value.slice(0, 10)}…` : "—"}
          </Text>
        </Tooltip>
      ),
    },
    {
      title: "目录组",
      dataIndex: "group_id",
      width: 160,
      render: (value: string) => groupNames[value] || value || "（未知目录组）",
    },
    {
      title: "子目录",
      dataIndex: "dir_rel",
      render: (value: string) => (
        <span className="mono" style={{ fontSize: 12, wordBreak: "break-all" }}>
          {value || "（根目录）"}
        </span>
      ),
    },
    {
      title: "来源",
      dataIndex: "source_label",
      width: 140,
      render: (value: string) => <Tag>{value || "AI 生成"}</Tag>,
    },
    { title: "命中次数", dataIndex: "hits", width: 90 },
    {
      title: "最近使用",
      width: 170,
      render: (_, record) => (
        <Text type="secondary" style={{ fontSize: 12 }}>
          {formatTime(record.last_used_at || record.updated_at)}
        </Text>
      ),
    },
    {
      title: "启用",
      dataIndex: "enabled",
      width: 80,
      render: (value: boolean, record) => (
        <Switch
          size="small"
          checked={value}
          loading={patternToggling === record.id}
          onChange={(checked) => void togglePatternEntry(record, checked)}
        />
      ),
    },
    {
      title: "操作",
      width: 90,
      render: (_, record) => (
        <Popconfirm
          title="删除这条规律？"
          description="删除后同款目录不会再自动套用。"
          onConfirm={() => void removePatternEntry(record)}
        >
          <Button size="small" danger>
            删除
          </Button>
        </Popconfirm>
      ),
    },
  ];

  if (!schema) {
    return <Empty description="正在读取配置..." />;
  }

  const renderGroupCard = (group: { key: string; label: string; fields: ConfigFieldSpec[] }) => (
    <Card
      key={group.key}
      id={`sec-setting-${group.key}`}
      data-section
      title={group.label}
      extra={
        group.key === "naming" ? (
          <Text type="secondary" style={{ fontSize: 12 }}>
            这组会随「命名预设」一起保存，也可在「3. 模板与预览」微调
          </Text>
        ) : group.key === "parse" ? (
          <Text type="secondary" style={{ fontSize: 12 }}>
            配置项由后端 Schema 驱动，保存后立即生效
          </Text>
        ) : null
      }
    >
      {group.key === "language" && (
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 16 }}
          message="语言设置是全局的，不随预设变化"
          description="TMDB 语言和作品名语言顺序对所有扫描、匹配和命名统一生效。切换命名预设或工作流预设都不会改变这两项；预设里也不再保存它们。"
        />
      )}
      {group.key === "providers" && (
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 16 }}
          message="接口地址与密钥属于全局设置，不会随预设导出或泄露"
          description="AI 辅助的启用开关与批量上限在「工作流预设」页配置；只发送文件名、目录名、候选标题等文本，绝不发送文件内容。"
        />
      )}
      {group.key === "workflow_ai" && (
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 16 }}
          message="AI 辅助行为随工作流预设保存"
          description="AI 接口地址、API Key 和模型名请到「设置」页配置；此处仅控制当前工作流是否启用 AI 辅助及单次处理条数。"
        />
      )}
      {group.fields.map((field) => (
        <Row key={field.key} gutter={16} style={{ marginBottom: 16 }}>
          <Col xs={24} md={7}>
            <div style={{ fontWeight: 500 }}>{field.label}</div>
            <Text type="secondary" style={{ fontSize: 12 }}>
              {field.key}
            </Text>
          </Col>
          <Col xs={24} md={9}>
            {renderField(field)}
          </Col>
          <Col xs={24} md={8}>
            <Text type="secondary" style={{ fontSize: 12 }}>
              {field.description}
            </Text>
          </Col>
        </Row>
      ))}
    </Card>
  );

  if (isWorkflowTab) {
    const wfDirty =
      wfDiffCount > 0 ||
      Boolean(
        currentWfPreset &&
          (wfNameDraft.trim() !== currentWfPreset.name ||
            (wfNamingIdDraft && wfNamingIdDraft !== currentWfPreset.naming_preset_id)),
      );
    return (
      <PageSections
        items={[
          { id: "sec-wf-preset", label: "工作流预设" },
          ...workflowGroups.map((group) => ({ id: `sec-setting-${group.key}`, label: group.label })),
          { id: "sec-patterns", label: "命名规律缓存" },
        ]}
        primaryAction={{
          label: "保存当前设置",
          hint: "写入 settings.json",
          loading: saving,
          onClick: () => void handleSave(),
        }}
      >
        <Space direction="vertical" size={14} style={{ width: "100%" }}>
          <div id="sec-wf-preset" data-section className="ani-preset-bar">
            <Row gutter={[12, 8]} align="middle">
              <Col flex="auto">
                <Space wrap size={8} align="center">
                  <Text strong>工作流预设</Text>
                  <Select
                    style={{ minWidth: 210 }}
                    value={workflowPresetId || undefined}
                    onChange={(value) => onWorkflowPresetChange?.(value)}
                    placeholder="选择工作流预设"
                    options={workflowPresets.map((item) => ({
                      value: item.id,
                      label: `${item.name}${item.is_default ? "（默认）" : ""}`,
                    }))}
                  />
                  <Input
                    style={{ width: 180 }}
                    value={wfNameDraft}
                    onChange={(event) => setWfNameDraft(event.target.value)}
                    placeholder="工作流预设名称"
                    disabled={!currentWfPreset}
                  />
                  {namingPresets.length > 0 && (
                    <Space size={4} align="center">
                      <Text type="secondary" style={{ fontSize: 12 }}>
                        关联命名预设
                      </Text>
                      <Select
                        style={{ minWidth: 160 }}
                        value={wfNamingIdDraft || undefined}
                        onChange={setWfNamingIdDraft}
                        disabled={!currentWfPreset}
                        options={namingPresets.map((item) => ({
                          value: item.id,
                          label: `${item.name}${item.is_default ? "（默认）" : ""}`,
                        }))}
                      />
                    </Space>
                  )}
                  {currentWfPreset?.is_default && (
                    <Tag color="gold" style={{ marginInlineEnd: 0 }}>
                      默认
                    </Tag>
                  )}
                  {wfDirty ? (
                    <Tag color="gold" style={{ marginInlineEnd: 0 }}>
                      已修改{wfDiffCount > 0 ? `（${wfDiffCount} 项）` : ""}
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
                  <Tooltip title="把下方所有工作流设置写入 settings.json，并同步更新到当前选中的工作流预设">
                    <Button
                      type="primary"
                      icon={<SaveOutlined />}
                      loading={wfSavingPreset}
                      disabled={!currentWfPreset}
                      onClick={() => void handleSaveWorkflowPreset()}
                    >
                      保存并更新预设
                    </Button>
                  </Tooltip>
                  <Button
                    onClick={() => {
                      setWfSaveAsName(currentWfPreset ? `${currentWfPreset.name} 副本` : "");
                      setWfSaveAsOpen(true);
                    }}
                  >
                    另存为
                  </Button>
                  <Button
                    icon={<CopyOutlined />}
                    disabled={!currentWfPreset}
                    onClick={() => void handleDuplicateWorkflowPreset()}
                  >
                    复制
                  </Button>
                  <Button
                    icon={<StarOutlined />}
                    disabled={!currentWfPreset || currentWfPreset.is_default}
                    onClick={() => void handleSetDefaultWorkflowPreset()}
                  >
                    设为默认
                  </Button>
                  <Button
                    danger
                    icon={<DeleteOutlined />}
                    disabled={!currentWfPreset || workflowPresets.length <= 1}
                    onClick={handleDeleteWorkflowPreset}
                  >
                    删除
                  </Button>
                </Space>
              </Col>
            </Row>
            <div style={{ marginTop: 8 }}>
              <Text type="secondary" style={{ fontSize: 12 }}>
                这里汇总所有影响扫描、识别、命名落点、执行方式、刮削与 AI 行为的工作流选项；点「保存并更新预设」可同时应用并写入当前预设，也可在「设置 → 外部联动」里把某套预设单独绑定给外部软件使用。
              </Text>
            </div>
          </div>

          {workflowGroups.map(renderGroupCard)}

          <Card
            id="sec-patterns"
            data-section
            title="命名规律缓存"
            extra={<Text type="secondary">共 {patternEntries.length} 条</Text>}
          >
            <Space direction="vertical" size={12} style={{ width: "100%" }}>
              <Alert
                type="info"
                showIcon
                message="同款目录自动套用"
                description="「同款目录」指目录组、子目录和文件名形状都完全一致。打开后，规律已通过自检的同款目录会自动套用，并在结果里标明来源为「缓存命中」；关掉后一律只当候选，等你确认。这个开关改完要保存设置。"
              />
              <Space wrap size={12}>
                <Switch
                  checked={Boolean(values["providers.ai_pattern_cache_auto_apply"])}
                  onChange={(checked) =>
                    updateValue("providers.ai_pattern_cache_auto_apply", checked)
                  }
                />
                <Text>
                  {values["providers.ai_pattern_cache_auto_apply"]
                    ? "已开启：同款目录会自动套用"
                    : "已关闭：同款目录只当候选"}
                </Text>
                <Button
                  size="small"
                  danger
                  loading={patternClearing}
                  disabled={!patternEntries.length}
                  onClick={clearPatternEntries}
                >
                  一键清空
                </Button>
              </Space>
              <Table
                rowKey="id"
                size="small"
                loading={patternLoading}
                columns={patternColumns}
                dataSource={patternEntries}
                pagination={false}
                scroll={{ x: 1080 }}
                locale={{ emptyText: <Empty description="还没有保存过命名规律" /> }}
              />
            </Space>
          </Card>

          <Card size="small">
            <Space wrap>
              <Button type="primary" icon={<SaveOutlined />} loading={saving} onClick={handleSave}>
                保存当前设置
              </Button>
              {currentWfPreset && (
                <Button loading={wfSavingPreset} onClick={() => void handleSaveWorkflowPreset()}>
                  保存并更新预设「{currentWfPreset.name}」
                </Button>
              )}
              <Text type="secondary" style={{ fontSize: 12 }}>
                语言、代理、API 密钥、网盘模式、外部联动与访问密码已统一归类到顶部「设置」页。
              </Text>
            </Space>
          </Card>

          <Modal
            title="另存为新工作流预设"
            open={wfSaveAsOpen}
            onCancel={() => setWfSaveAsOpen(false)}
            onOk={() => void handleSaveAsWorkflowPreset()}
            okText="保存"
            confirmLoading={wfSavingPreset}
            width={420}
          >
            <Space direction="vertical" size={10} style={{ width: "100%" }}>
              <Input
                value={wfSaveAsName}
                onChange={(event) => setWfSaveAsName(event.target.value)}
                onPressEnter={() => void handleSaveAsWorkflowPreset()}
                placeholder="例如：Ani-Radar 115 云盘入库"
              />
              <Text type="secondary" style={{ fontSize: 12 }}>
                会把当前页面里的工作流设置以及上方选中的关联命名预设一起打包保存为新预设。
              </Text>
            </Space>
          </Modal>
        </Space>
      </PageSections>
    );
  }

    return (
    <PageSections
      items={[
        { id: "sec-env", label: "运行环境" },
        { id: "sec-auto-execute", label: "自动执行" },
        { id: "sec-network-drive", label: "网盘模式与限速" },
        ...systemGroups.map((group) => ({ id: `sec-setting-${group.key}`, label: group.label })),
        { id: "sec-network", label: "网络连通性" },
        { id: "sec-integration", label: "外部联动" },
        { id: "sec-auth", label: "访问密码" },
      ]}
      primaryAction={{
        label: "保存设置",
        hint: "写入 settings.json",
        loading: saving,
        onClick: () => void handleSave(),
      }}
    >
    <Space direction="vertical" size={14} style={{ width: "100%" }}>
      <Row gutter={[14, 14]}>
        <Col xs={24} xxl={12}>
          <Card id="sec-env" data-section title="运行环境" style={{ height: "100%" }}>
            <Alert
              type="info"
              showIcon
              message={`媒体根目录：${schema.media_root}`}
              description="所有扫描路径都必须位于此目录内。本页集中管理不随预设变化的全局配置、凭据与安全选项；影响扫描/执行/刮削的工作流参数请在顶部「工作流预设」页配置。"
            />
            {configNotices.length > 0 && (
              <Alert
                type="warning"
                showIcon
                style={{ marginTop: 10 }}
                message="检测到配置文件里的中文目录名被重复编码，已经自动修复并写回"
                description={
                  <div>
                    {configNotices.map((notice) => (
                      <div key={notice.key}>
                        {notice.key === "parse.special_dir_names" ? "特典类目录名" : "通用目录名"}：
                        <Text delete>{notice.before}</Text>
                        <Text> → </Text>
                        <Text strong>{notice.after}</Text>
                      </div>
                    ))}
                  </div>
                }
              />
            )}
            {rules.length > 0 && (
              <Collapse
                style={{ marginTop: 10 }}
                items={[
                  {
                    key: "rules",
                    label: `识别规则（${rules.length} 条，数据驱动，可扩展）`,
                    children: (
                      <Space direction="vertical" size={10} style={{ width: "100%" }}>
                        <Space wrap>
                          <Button size="small" onClick={openCreateRule}>
                            新增规则
                          </Button>
                          <Popconfirm
                            title="恢复内置规则？"
                            description="只重置内置规则，你自己新增的规则会保留。"
                            onConfirm={() => void restoreRules()}
                          >
                            <Button size="small">恢复内置默认</Button>
                          </Popconfirm>
                          <Text type="secondary" style={{ fontSize: 12 }}>
                            改动只对下一次扫描生效；内置规则不可删除。
                          </Text>
                        </Space>
                        <Table
                          rowKey="id"
                          size="small"
                          columns={ruleColumns}
                          dataSource={rules}
                          pagination={false}
                          scroll={{ x: 1100 }}
                        />
                      </Space>
                    ),
                  },
                ]}
              />
            )}
          </Card>
        </Col>
        <Col xs={24} xxl={12}>
          <Card id="sec-auto-execute" data-section title="自动执行" style={{ height: "100%" }}>
            <Alert
              type="warning"
              showIcon
              message="自动执行开启后程序可能在无人看守时改动真实文件，请先确认风险"
              description={
                <ul style={{ margin: 0, paddingLeft: 18, fontSize: 12 }}>
                  <li>配置有误时可能改错真实文件；撤销依赖执行记录，覆盖后未必能恢复。</li>
                  <li>此开关仅允许自动执行；每次执行仍需单独一次性授权，且四项门槛必须全绿。</li>
                </ul>
              }
            />
            <Row gutter={12} align="middle" style={{ marginTop: 14 }}>
              <Col xs={24} md={10}>
                <div style={{ fontWeight: 500 }}>允许自动执行（每次仍需单独授权）</div>
                <Text type="secondary" style={{ fontSize: 12 }}>
                  execution.auto_execute_enabled
                </Text>
              </Col>
              <Col xs={24} md={14}>
                <Space size={10} wrap>
                  <Switch
                    checked={Boolean(values["execution.auto_execute_enabled"])}
                    onChange={(checked) => updateValue("execution.auto_execute_enabled", checked)}
                  />
                  <Text>
                    {values["execution.auto_execute_enabled"]
                      ? "已开启：仍需每次单独授权"
                      : "已关闭（默认）"}
                  </Text>
                </Space>
              </Col>
            </Row>
          </Card>
        </Col>
      </Row>

      <Card
        id="sec-network-drive"
        data-section
        title="网盘模式与限速"
        extra={
          <Tag color={values["execution.network_drive_mode"] ? "blue" : "default"}>
            {values["execution.network_drive_mode"] ? "已开启" : "未开启"}
          </Tag>
        }
      >
        <Space direction="vertical" size={16} style={{ width: "100%" }}>
          {networkDriveField && (
            <Row gutter={16} align="middle">
              <Col xs={24} md={7}>
                <div style={{ fontWeight: 500 }}>{networkDriveField.label}</div>
                <Text type="secondary" style={{ fontSize: 12 }}>
                  {networkDriveField.key}
                </Text>
              </Col>
              <Col xs={24} md={9}>
                <Space size={10} wrap>
                  <Switch
                    checked={Boolean(values[networkDriveField.key])}
                    onChange={(checked) => updateValue(networkDriveField.key, checked)}
                  />
                  <Text>
                    {values[networkDriveField.key] ? "已开启（低 IO 防风控）" : "已关闭（全速）"}
                  </Text>
                </Space>
              </Col>
              <Col xs={24} md={8}>
                <Text type="secondary" style={{ fontSize: 12 }}>
                  {networkDriveField.description}
                </Text>
              </Col>
            </Row>
          )}

          <Row gutter={16} align="top">
            <Col xs={24} md={7}>
              <div style={{ fontWeight: 500 }}>网盘限速地址</div>
              <Text type="secondary" style={{ fontSize: 12 }}>
                execution.network_drive_paths
              </Text>
            </Col>
            <Col xs={24} md={17}>
              <NetworkDrivePathsEditor
                value={String(values["execution.network_drive_paths"] ?? "")}
                mediaRoot={schema.media_root}
                onChange={(next) => updateValue("execution.network_drive_paths", next)}
              />
            </Col>
          </Row>

          <div
            style={{
              paddingTop: 12,
              borderTop: "1px solid var(--ani-border)",
            }}
          >
            {throttleFields.map((field) => (
              <Row key={field.key} gutter={16} style={{ marginBottom: 14 }}>
                <Col xs={24} md={7}>
                  <div style={{ fontWeight: 500 }}>{field.label}</div>
                  <Text type="secondary" style={{ fontSize: 12 }}>
                    {field.key}
                  </Text>
                </Col>
                <Col xs={24} md={9}>
                  {renderField(field)}
                </Col>
                <Col xs={24} md={8}>
                  <Text type="secondary" style={{ fontSize: 12 }}>
                    {field.description}
                  </Text>
                </Col>
              </Row>
            ))}
          </div>
        </Space>
      </Card>

      {systemGroups.map(renderGroupCard)}

      <Card
        id="sec-network"
        data-section
        title="网络连通性测试"
        extra={<Text type="secondary">使用上方代理和 API Key</Text>}
      >
        <Space direction="vertical" size={12} style={{ width: "100%" }}>
          <Space wrap>
            <Button icon={<ApiOutlined />} loading={testing} onClick={handleTest}>
              测试 TMDB 连通性
            </Button>
            <Button icon={<ApiOutlined />} loading={aiTesting} onClick={handleAiTest}>
              测试 AI 连通性
            </Button>
            <Text type="secondary" style={{ fontSize: 12 }}>
              容器连宿主机代理请填 http://host.docker.internal:端口
            </Text>
          </Space>
          {testResult && (
            <Alert
              type={testResult.ok ? "success" : "error"}
              showIcon
              message={testResult.message}
              description={
                testResult.detail ||
                (testResult.proxy ? "本次通过代理连接 TMDB" : "本次为直连")
              }
            />
          )}
          {aiTestResult && (
            <Alert
              type={aiTestResult.ok ? "success" : "error"}
              showIcon
              message={aiTestResult.message}
              description={
                aiTestResult.detail ||
                (aiTestResult.proxy ? "本次通过代理连接 AI 接口" : "本次为直连")
              }
            />
          )}
        </Space>
      </Card>

      <IntegrationCard />

      <Card
        id="sec-auth"
        data-section
        title="访问密码"
        extra={<Text type="secondary">仅保存不可逆哈希</Text>}
      >
        <Space direction="vertical" size={12} style={{ width: "100%" }}>
          <Alert
            type={authEnabled ? "success" : "info"}
            showIcon
            message={authEnabled ? "访问密码已开启" : "当前未设置访问密码"}
            description={
              authEnabled
                ? "打开网页需要先登录，登录状态约 7 天；忘记密码时可在 settings.json 里删除 auth 字段并重启容器。"
                : "保持现在「直接打开就能用」的状态。设置后所有接口（健康检查除外）都需要登录。"
            }
          />
          <Space wrap>
            <Button
              type="primary"
              onClick={() => {
                setPasswordValue("");
                setPasswordOpen(true);
              }}
            >
              {authEnabled ? "修改密码" : "设置访问密码"}
            </Button>
            {authEnabled && (
              <Popconfirm
                title="关闭访问密码？"
                description="关闭后打开网页不再需要登录。"
                onConfirm={() => void disablePassword()}
              >
                <Button danger>关闭密码</Button>
              </Popconfirm>
            )}
            {authEnabled && <Button onClick={() => void logout()}>退出登录</Button>}
          </Space>
        </Space>
      </Card>

      <Card size="small">
        <Space wrap>
          <Button type="primary" icon={<SaveOutlined />} loading={saving} onClick={handleSave}>
            保存设置
          </Button>
          <Text type="secondary" style={{ fontSize: 12 }}>
            配置保存在 /config/settings.json，保存后立即生效，也可随时点击左侧「保存设置」按钮。
          </Text>
        </Space>
      </Card>

      <Modal
        title={authEnabled ? "修改访问密码" : "设置访问密码"}
        open={passwordOpen}
        onCancel={() => setPasswordOpen(false)}
        onOk={() => void savePassword()}
        okText="保存"
        confirmLoading={passwordSaving}
        width={420}
      >
        <Space direction="vertical" size={12} style={{ width: "100%" }}>
          <Input.Password
            placeholder="至少 4 个字符"
            value={passwordValue}
            onChange={(event) => setPasswordValue(event.target.value)}
            onPressEnter={() => void savePassword()}
          />
          <Text type="secondary">
            密码只以不可逆哈希保存在 settings.json，接口和界面都不会显示原文。修改后其他设备需要用新密码重新登录。
          </Text>
        </Space>
      </Modal>

      <Modal
        title={editingRule ? "编辑识别规则" : "新增识别规则"}
        open={ruleModalOpen}
        onCancel={() => setRuleModalOpen(false)}
        onOk={() => void saveRuleDraft()}
        okText="保存"
        confirmLoading={ruleSaving}
        width={640}
      >
        <Space direction="vertical" size={10} style={{ width: "100%" }}>
          <div>
            <div style={{ fontWeight: 500 }}>规则名称</div>
            <Input
              value={ruleDraft.name}
              onChange={(event) => setRuleDraft((prev) => ({ ...prev, name: event.target.value }))}
              placeholder="例如：方括号集号"
            />
          </div>
          <Space wrap size={12}>
            <div>
              <div style={{ fontWeight: 500 }}>适用范围</div>
              <Select
                style={{ width: 150 }}
                value={ruleDraft.scope}
                onChange={(scope) => setRuleDraft((prev) => ({ ...prev, scope }))}
                options={[
                  { value: "filename", label: "文件名" },
                  { value: "dirname", label: "目录名" },
                ]}
              />
            </div>
            <div>
              <div style={{ fontWeight: 500 }}>识别类型</div>
              <Select
                style={{ width: 150 }}
                value={ruleDraft.kind}
                onChange={(kind) => setRuleDraft((prev) => ({ ...prev, kind }))}
                options={[
                  { value: "episode", label: "集号" },
                  { value: "special", label: "特典" },
                  { value: "movie", label: "剧场版" },
                  { value: "season", label: "季" },
                  { value: "any", label: "任意" },
                ]}
              />
            </div>
            <div>
              <div style={{ fontWeight: 500 }}>优先级（0-200，越小越先）</div>
              <InputNumber
                style={{ width: 150 }}
                min={0}
                max={200}
                value={ruleDraft.priority}
                onChange={(value) =>
                  setRuleDraft((prev) => ({ ...prev, priority: Number(value ?? 0) }))
                }
              />
            </div>
            <div>
              <div style={{ fontWeight: 500 }}>启用</div>
              <Switch
                checked={ruleDraft.enabled}
                onChange={(enabled) => setRuleDraft((prev) => ({ ...prev, enabled }))}
              />
            </div>
          </Space>
          <div>
            <div style={{ fontWeight: 500 }}>正则表达式</div>
            <Input.TextArea
              rows={4}
              className="mono"
              value={ruleDraft.regex}
              onChange={(event) => setRuleDraft((prev) => ({ ...prev, regex: event.target.value }))}
              placeholder="例如：第\\s*(?P<episode>\\d{1,4})\\s*[集话]"
            />
          </div>
          <div>
            <div style={{ fontWeight: 500 }}>说明</div>
            <Input
              value={ruleDraft.description}
              onChange={(event) =>
                setRuleDraft((prev) => ({ ...prev, description: event.target.value }))
              }
            />
          </div>
          <div>
            <div style={{ fontWeight: 500 }}>示例</div>
            <Input
              value={ruleDraft.sample}
              onChange={(event) => setRuleDraft((prev) => ({ ...prev, sample: event.target.value }))}
            />
          </div>
          <Alert type="info" showIcon message="保存后只对下一次扫描生效" />
        </Space>
      </Modal>
    </Space>
    </PageSections>
  );
}
