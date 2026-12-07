import { useEffect, useMemo, useState } from "react";
import { Alert, Button, Card, Empty, Modal, Space, Table, Tag, Tooltip, Typography, message } from "antd";
import { RobotOutlined } from "@ant-design/icons";
import type { ColumnsType } from "antd/es/table";
import { api } from "../../api";
import type {
  AiStatus,
  ParsedFile,
  PatternApplyResult,
  PatternCheckItem,
  PatternDecisionRecord,
  PatternDecisionValue,
  PatternFileValues,
  PatternProposeResult,
  PatternSampleRow,
  ScanPayload,
} from "../../types";

const { Text } = Typography;

const PATTERN_KIND_LABELS: Record<string, string> = {
  episode: "正片",
  special: "特典",
  movie: "剧场版",
  collection: "合集",
  unknown: "未识别",
};

type PatternDirStatus =
  | "pending"
  | "proposal"
  | "candidate_only"
  | "abandoned"
  | "cached"
  | "applied";

const PATTERN_STATUS_META: Record<PatternDirStatus, { label: string; color?: string }> = {
  pending: { label: "未分析" },
  proposal: { label: "可应用", color: "green" },
  candidate_only: { label: "只能当候选", color: "orange" },
  abandoned: { label: "已放弃" },
  cached: { label: "已套用缓存", color: "blue" },
  applied: { label: "已应用", color: "blue" },
};

const PATTERN_FIELD_LABELS: Record<string, string> = {
  kind: "类型",
  episode: "集号",
  season: "季号",
  special_no: "特典序号",
  version: "版本",
};

interface PatternDirRow {
  key: string;
  group_id: string;
  group_name: string;
  dir_rel: string;
  count: number;
  movies: number;
  cached: boolean;
  applied: boolean;
  source_label: string;
}

const dirOfFile = (row: ParsedFile) => {
  const parts = String(row.rel_path || "").replace(/\\/g, "/").split("/").filter(Boolean);
  return parts.slice(0, -1).join("/");
};

const patternKey = (groupId: string, dirRel: string) => `${groupId}||${dirRel}`;

const humanError = (error: unknown, fallback: string) => {
  const text = error instanceof Error ? error.message : "";
  return /[\u4e00-\u9fa5]/.test(text) ? text : fallback;
};

const describeValues = (values: PatternFileValues) => {
  const parts: string[] = [];
  if (values.kind) parts.push(PATTERN_KIND_LABELS[values.kind] ?? values.kind);
  if (values.season !== null && values.season !== undefined) {
    parts.push(`第 ${values.season} 季`);
  }
  if (values.episode !== null && values.episode !== undefined && values.episode !== "") {
    parts.push(`第 ${values.episode} 集`);
  }
  if (values.special_no !== null && values.special_no !== undefined) {
    parts.push(`特典 ${values.special_no}`);
  }
  if (values.version !== null && values.version !== undefined && values.version !== "") {
    parts.push(`v${values.version}`);
  }
  return parts.length ? parts.join(" · ") : "未识别";
};

const patternCheckColumns: ColumnsType<PatternCheckItem> = [
  { title: "检查项", dataIndex: "label", width: 230 },
  {
    title: "结果",
    dataIndex: "ok",
    width: 90,
    render: (ok: boolean) => <Tag color={ok ? "green" : "red"}>{ok ? "通过" : "没通过"}</Tag>,
  },
  {
    title: "说明",
    dataIndex: "detail",
    render: (value: string, record) => (
      <div>
        <Text style={{ fontSize: 12 }}>{value}</Text>
        {record.examples?.length > 0 && (
          <div>
            <Text type="secondary" style={{ fontSize: 12 }}>
              {record.examples.join("、")}
            </Text>
          </div>
        )}
      </div>
    ),
  },
];

const patternSampleColumns: ColumnsType<PatternSampleRow> = [
  {
    title: "原文件名",
    dataIndex: "original",
    width: 210,
    render: (value: string, record) => (
      <div>
        <div className="preview-name" style={{ wordBreak: "break-all", fontSize: 12 }}>
          {value}
        </div>
        <Text type="secondary" style={{ fontSize: 12 }}>
          {record.position}
        </Text>
      </div>
    ),
  },
  {
    title: "新文件名 / 路径",
    width: 260,
    render: (_, record) =>
      record.new_name ? (
        <div>
          <div className="preview-name" style={{ wordBreak: "break-all", fontSize: 12 }}>
            {record.new_name}
          </div>
          <Text type="secondary" style={{ fontSize: 12 }} ellipsis={{ tooltip: record.new_path }}>
            {record.new_path}
          </Text>
        </div>
      ) : (
        <Text type="secondary" style={{ fontSize: 12 }}>
          没有生成新文件名
        </Text>
      ),
  },
  {
    title: "判断依据",
    width: 210,
    render: (_, record) =>
      record.evidence.length ? (
        <Text style={{ fontSize: 12 }}>{record.evidence.join("；")}</Text>
      ) : (
        <Text type="secondary" style={{ fontSize: 12 }}>
          —
        </Text>
      ),
  },
  {
    title: "可疑提示",
    width: 150,
    render: (_, record) =>
      record.suspects.length ? (
        <Tag color="orange" style={{ whiteSpace: "normal" }}>
          {record.suspects.join("；")}
        </Tag>
      ) : (
        <Text type="secondary" style={{ fontSize: 12 }}>
          未发现
        </Text>
      ),
  },
  {
    title: "内置 / AI 对照",
    width: 230,
    render: (_, record) => (
      <div style={{ fontSize: 12 }}>
        <div>内置：{describeValues(record.builtin)}</div>
        <div>AI：{describeValues(record.ai)}</div>
      </div>
    ),
  },
  {
    title: "改动",
    dataIndex: "changed",
    width: 90,
    render: (changed: boolean) => (changed ? <Tag color="orange">会改动</Tag> : <Tag>不变</Tag>),
  },
];

interface Props {
  scan: ScanPayload;
  aiStatus: AiStatus | null;
  onApplied: (scanId: string) => Promise<void>;
}

/** 匹配页的「AI 分析命名规律」板块与结果确认弹窗。 */
export default function PatternAnalysisSection({ scan, aiStatus, onApplied }: Props) {
  const [patternResults, setPatternResults] = useState<Record<string, PatternProposeResult>>({});
  const [patternDecisions, setPatternDecisions] = useState<Record<string, PatternDecisionRecord>>(
    {},
  );
  const [patternTarget, setPatternTarget] = useState<PatternDirRow | null>(null);
  const [patternOpen, setPatternOpen] = useState(false);
  const [patternBusy, setPatternBusy] = useState("");
  const [patternDecisionSaving, setPatternDecisionSaving] = useState("");
  const [patternApplying, setPatternApplying] = useState(false);

  const loadPatternMeta = async () => {
    try {
      const result = await api.aiPatterns();
      const map: Record<string, PatternDecisionRecord> = {};
      for (const item of result.decisions) {
        map[patternKey(item.group_id, item.dir_rel)] = item;
      }
      setPatternDecisions(map);
    } catch {
      // 读不到取舍记录不影响匹配主流程
    }
  };

  useEffect(() => {
    setPatternResults({});
    void loadPatternMeta();
  }, [scan.scan_id]);

  const patternDirs = useMemo<PatternDirRow[]>(() => {
    const groupNames = new Map((scan.groups ?? []).map((item) => [item.id, item.name]));
    const map = new Map<string, PatternDirRow>();
    for (const file of scan.files ?? []) {
      if (file.category !== "video") continue;
      const groupId = String(file.group_id || "");
      const dirRel = dirOfFile(file);
      const key = patternKey(groupId, dirRel);
      const row =
        map.get(key) ?? {
          key,
          group_id: groupId,
          group_name: groupNames.get(groupId) || groupId || "未分组",
          dir_rel: dirRel,
          count: 0,
          movies: 0,
          cached: false,
          applied: false,
          source_label: "",
        };
      row.count += 1;
      if (String(file.kind) === "movie") row.movies += 1;
      const candidate = file.pattern_candidate;
      if (candidate?.source === "cache_hit" && candidate.auto_applied) {
        row.cached = true;
        row.source_label = candidate.source_label || "AI 规律（缓存命中）";
      } else if (candidate?.confirmed) {
        row.applied = true;
        row.source_label = candidate.source_label || "AI 规律（已确认）";
      }
      map.set(key, row);
    }
    return [...map.values()].sort(
      (a, b) =>
        a.group_name.localeCompare(b.group_name, "zh-CN") ||
        a.dir_rel.localeCompare(b.dir_rel, "zh-CN"),
    );
  }, [scan]);

  const patternStatusOf = (dir: PatternDirRow): PatternDirStatus => {
    const result = patternResults[dir.key];
    if (result?.status === "proposal") return "proposal";
    if (result?.status === "candidate_only") return "candidate_only";
    if (result?.status === "abandoned") return "abandoned";
    if (dir.cached) return "cached";
    if (dir.applied) return "applied";
    if (patternDecisions[dir.key]?.decision === "rejected") return "abandoned";
    return "pending";
  };

  const patternResult = patternTarget ? patternResults[patternTarget.key] : null;

  const analyzePattern = async (dir: PatternDirRow) => {
    setPatternBusy(dir.key);
    try {
      const result = await api.aiPatternPropose({
        scan_id: scan.scan_id,
        group_id: dir.group_id,
        dir_rel: dir.dir_rel,
      });
      setPatternResults((prev) => ({ ...prev, [dir.key]: result }));
      setPatternTarget(dir);
      setPatternOpen(true);
      if (result.status === "proposal") {
        message.success("分析完成：5 项自检全部通过，确认后才会写入");
      } else if (result.status === "candidate_only") {
        message.warning("分析完成：只能当候选，不会自动写入");
      } else {
        message.warning(result.message || "这次分析没有通过，已整批放弃");
      }
    } catch (error) {
      message.error(`分析失败：${humanError(error, "请检查 AI 设置后重试")}`);
    } finally {
      setPatternBusy("");
    }
  };

  const openPatternResult = (dir: PatternDirRow) => {
    setPatternTarget(dir);
    setPatternOpen(true);
  };

  const confirmApplyPattern = () => {
    if (!patternTarget || !patternResult?.structure) return;
    const target = patternTarget;
    const result = patternResult;
    const written = Math.max(target.count - target.movies, 0);
    Modal.confirm({
      title: "确认应用这份命名规律？",
      content: (
        <div>
          <div>
            目录：{target.group_name} / {target.dir_rel || "（根目录）"}
          </div>
          <div style={{ marginTop: 8 }}>
            将写入 <strong>{written}</strong> 行识别结果，跳过 <strong>{target.movies}</strong>{" "}
            行（剧场版不参与）。
          </div>
          <div style={{ marginTop: 8, color: "var(--ani-text-tertiary)" }}>
            只改识别结果，不改文件名。应用前会再自检一次，不通过就整批取消。
          </div>
        </div>
      ),
      okText: "确认应用",
      cancelText: "先不应用",
      onOk: async () => {
        setPatternApplying(true);
        try {
          const applied: PatternApplyResult = await api.aiPatternApply({
            scan_id: scan.scan_id,
            group_id: target.group_id,
            dir_rel: target.dir_rel,
            structure: result.structure!,
            source: "ai",
          });
          if (applied.written > 0) {
            message.success(`已写入 ${applied.written} 行，跳过 ${applied.skipped} 行`);
            setPatternOpen(false);
            setPatternResults((prev) => {
              const next = { ...prev };
              delete next[target.key];
              return next;
            });
            await onApplied(scan.scan_id);
            await loadPatternMeta();
          } else {
            message.warning(applied.message || "没有写入任何内容");
          }
        } catch (error) {
          message.error(`应用失败：${humanError(error, "请稍后再试")}`);
        } finally {
          setPatternApplying(false);
        }
      },
    });
  };

  const decidePattern = async (decision: PatternDecisionValue) => {
    if (!patternTarget) return;
    const target = patternTarget;
    setPatternDecisionSaving(decision);
    try {
      const entry = await api.aiPatternDecision({
        group_id: target.group_id,
        dir_rel: target.dir_rel,
        decision,
        structure: patternResults[target.key]?.structure,
      });
      setPatternDecisions((prev) => ({ ...prev, [target.key]: entry }));
      if (decision === "rejected") {
        setPatternResults((prev) => {
          const next = { ...prev };
          delete next[target.key];
          return next;
        });
        message.success("已记下：不再提醒这个目录；需要时仍可重新分析");
      } else if (decision === "later") {
        message.info("已记下：稍后再看");
      } else {
        message.success("已记下：采用这条规律");
        if (patternResults[target.key]?.status === "proposal") {
          confirmApplyPattern();
        }
      }
    } catch (error) {
      message.error(`记录失败：${humanError(error, "请稍后再试")}`);
    } finally {
      setPatternDecisionSaving("");
    }
  };

  const patternColumns: ColumnsType<PatternDirRow> = [
    {
      title: "目录组",
      dataIndex: "group_name",
      width: 190,
      render: (value: string) => <Text strong>{value}</Text>,
    },
    {
      title: "子目录",
      dataIndex: "dir_rel",
      render: (value: string) => (
        <span className="mono" style={{ wordBreak: "break-all", fontSize: 12 }}>
          {value || "（根目录）"}
        </span>
      ),
    },
    {
      title: "视频",
      dataIndex: "count",
      width: 110,
      render: (value: number, record) => (
        <Text type="secondary">
          {value} 个{record.movies > 0 ? `（剧场版 ${record.movies}）` : ""}
        </Text>
      ),
    },
    {
      title: "状态",
      width: 130,
      render: (_, record) => {
        const status = patternStatusOf(record);
        const meta = PATTERN_STATUS_META[status];
        return (
          <Space direction="vertical" size={0}>
            <Tag color={meta.color}>{meta.label}</Tag>
            {status === "abandoned" && (
              <Text type="secondary" style={{ fontSize: 12 }}>
                不再主动提醒
              </Text>
            )}
            {(status === "cached" || status === "applied") && record.source_label && (
              <Text type="secondary" style={{ fontSize: 12 }}>
                {record.source_label}
              </Text>
            )}
          </Space>
        );
      },
    },
    {
      title: "操作",
      width: 260,
      render: (_, record) => {
        const result = patternResults[record.key];
        return (
          <Space size={4} wrap>
            <Tooltip
              title={
                !aiStatus
                  ? "AI 状态加载中"
                  : !aiStatus.configured
                    ? aiStatus.message
                    : "内置规则优先；只有手动点击才会调用 AI，只发送目录名和文件名"
              }
            >
              <Button
                size="small"
                icon={<RobotOutlined />}
                loading={patternBusy === record.key}
                disabled={!aiStatus?.configured || Boolean(patternBusy)}
                onClick={() => void analyzePattern(record)}
              >
                {patternBusy === record.key
                  ? "正在分析…"
                  : result
                    ? "重新分析"
                    : "AI 分析命名规律"}
              </Button>
            </Tooltip>
            {result && (
              <Button size="small" type="link" onClick={() => openPatternResult(record)}>
                查看结果
              </Button>
            )}
          </Space>
        );
      },
    },
  ];

  return (
    <>
      <Card
        id="sec-ai-pattern"
        data-section
        title={
          <Space>
            <RobotOutlined />
            AI 分析命名规律（可选）
          </Space>
        }
        extra={<Text type="secondary">内置规则优先，AI 只在手动分析时才用</Text>}
      >
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 12 }}
          message="内置规则优先：只有你手动点「分析」时，才会让 AI 试一次"
          description="内置规则能识别的目录不需要用这里；内置规则解释不了时，再点「分析」让 AI 试着提一套分段规律。只把目录名和文件名发给 AI，不发视频内容；一次只分析一个子目录。分析通过 5 项自检后才会出现「应用」按钮，应用前还会再确认一次要改多少行。已经点过「不采用」的目录不会再主动提醒。"
        />
        <Table
          rowKey="key"
          size="small"
          columns={patternColumns}
          dataSource={patternDirs}
          pagination={{
            pageSize: 8,
            showSizeChanger: false,
            showTotal: (total) => `共 ${total} 个目录`,
          }}
          locale={{ emptyText: <Empty description="扫描结果里还没有视频目录" /> }}
          scroll={{ x: 880 }}
        />
      </Card>

      <Modal
        title={
          patternTarget
            ? `命名规律分析结果 · ${patternTarget.group_name} / ${patternTarget.dir_rel || "（根目录）"}`
            : "命名规律分析结果"
        }
        open={patternOpen && Boolean(patternResult) && Boolean(patternTarget)}
        width={1080}
        onCancel={() => setPatternOpen(false)}
        footer={
          patternResult ? (
            <Space wrap>
              {patternResult.status === "proposal" && patternResult.structure && (
                <Button type="primary" loading={patternApplying} onClick={confirmApplyPattern}>
                  应用这份规律
                </Button>
              )}
              {patternResult.status !== "abandoned" && (
                <Button
                  loading={patternDecisionSaving === "adopted"}
                  disabled={Boolean(patternDecisionSaving)}
                  onClick={() => void decidePattern("adopted")}
                >
                  采用
                </Button>
              )}
              <Button
                danger
                loading={patternDecisionSaving === "rejected"}
                disabled={Boolean(patternDecisionSaving)}
                onClick={() => void decidePattern("rejected")}
              >
                不采用
              </Button>
              <Button
                loading={patternDecisionSaving === "later"}
                disabled={Boolean(patternDecisionSaving)}
                onClick={() => void decidePattern("later")}
              >
                稍后再说
              </Button>
              <Button onClick={() => setPatternOpen(false)}>关闭</Button>
            </Space>
          ) : null
        }
      >
        {patternResult && (
          <Space direction="vertical" size={14} style={{ width: "100%" }}>
            <Alert
              type={
                patternResult.status === "proposal"
                  ? "success"
                  : patternResult.status === "candidate_only"
                    ? "warning"
                    : "error"
              }
              showIcon
              message={
                patternResult.status === "proposal"
                  ? "结论：可以应用"
                  : patternResult.status === "candidate_only"
                    ? "结论：只能当候选"
                    : "结论：已放弃"
              }
              description={
                <div>
                  <div>{patternResult.message}</div>
                  {patternResult.status === "candidate_only" && (
                    <div style={{ marginTop: 6 }}>
                      和内置识别有冲突时按内置优先处理，不会自动写入；请对比下面的两边依据后再决定。
                    </div>
                  )}
                  {patternResult.status === "abandoned" && (
                    <div style={{ marginTop: 6 }}>
                      缓存没有写入，识别字段也没有改动，这个目录继续按内置规则处理。
                    </div>
                  )}
                </div>
              }
            />

            <div>
              <Space wrap size={8}>
                <Text strong>自检结果</Text>
                {patternResult.attempts ? (
                  <Text type="secondary" style={{ fontSize: 12 }}>
                    共问了 AI {patternResult.attempts} 次
                  </Text>
                ) : null}
                <Text type="secondary" style={{ fontSize: 12 }}>
                  目标目录共 {patternResult.target_count} 个视频
                </Text>
              </Space>
              {patternResult.checks.length > 0 ? (
                <Table
                  style={{ marginTop: 8 }}
                  rowKey="key"
                  size="small"
                  pagination={false}
                  columns={patternCheckColumns}
                  dataSource={patternResult.checks}
                />
              ) : (
                <Text type="secondary" style={{ display: "block", marginTop: 6 }}>
                  这次没有产生自检结果。
                </Text>
              )}
            </div>

            {patternResult.conflicts && Object.keys(patternResult.conflicts).length > 0 && (
              <div>
                <Text strong>与内置识别的冲突（内置优先，不会自动写入）</Text>
                <div style={{ marginTop: 8 }}>
                  {Object.entries(patternResult.conflicts).map(([filename, fields]) => (
                    <div key={filename} style={{ fontSize: 12, marginBottom: 6 }}>
                      <Text style={{ fontSize: 12 }}>{filename}</Text>
                      {Object.entries(fields).map(([key, value]) => (
                        <Tag key={key} color="orange" style={{ marginLeft: 6 }}>
                          {PATTERN_FIELD_LABELS[key] ?? key}：内置 {String(value.builtin ?? "空")} /
                          AI {String(value.ai ?? "空")}
                        </Tag>
                      ))}
                    </div>
                  ))}
                </div>
              </div>
            )}

            <div>
              <Space wrap size={8}>
                <Text strong>样例预览</Text>
                <Text type="secondary" style={{ fontSize: 12 }}>
                  前 3 条 + 后 3 条真实结果；只预览，不会改文件名
                </Text>
              </Space>
              {patternResult.sample.length > 0 ? (
                <Table
                  style={{ marginTop: 8 }}
                  rowKey={(record) => record.file_id}
                  size="small"
                  pagination={false}
                  columns={patternSampleColumns}
                  dataSource={patternResult.sample}
                  scroll={{ x: 1120 }}
                />
              ) : (
                <Text type="secondary" style={{ display: "block", marginTop: 6 }}>
                  这次没有可展示的样例。
                </Text>
              )}
            </div>

            {patternResult.mismatched.length > 0 && (
              <Alert
                type="warning"
                showIcon
                message={`对不上的文件（${patternResult.mismatched.length} 个）`}
                description={patternResult.mismatched.slice(0, 8).join("、")}
              />
            )}
          </Space>
        )}
      </Modal>
    </>
  );
}
