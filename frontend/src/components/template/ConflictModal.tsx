import { useEffect, useState } from "react";
import { Alert, Button, Card, Checkbox, Modal, Select, Space, Table, Typography, message } from "antd";
import { api } from "../../api";
import type { ConflictAction, ConflictItem, ConflictView, OperationProgress } from "../../types";

const { Text } = Typography;

const RESOLVE_LABELS: Record<string, string> = {
  skip: "跳过",
  overwrite: "覆盖",
  suffix: "生成副本",
  "merge-skip": "合并（同名项跳过）",
  "merge-overwrite": "合并（同名项覆盖）",
  "merge-suffix": "合并（同名项生成副本）",
};

const FILE_ACTION_OPTIONS: { value: ConflictAction; label: string }[] = [
  { value: "skip", label: "跳过" },
  { value: "overwrite", label: "覆盖" },
  { value: "suffix", label: "生成副本" },
];

const FOLDER_ACTION_OPTIONS: { value: ConflictAction; label: string }[] = [
  { value: "skip", label: "整体跳过" },
  { value: "overwrite", label: "整体覆盖" },
  { value: "suffix", label: "整体生成副本" },
  { value: "merge-skip", label: "合并：同名项跳过" },
  { value: "merge-overwrite", label: "合并：同名项覆盖" },
  { value: "merge-suffix", label: "合并：同名项生成副本" },
];

function basename(path: string): string {
  const parts = path.replace(/\\/g, "/").split("/");
  return parts[parts.length - 1] || path;
}

export function statsText(stats: {
  file_skip?: number;
  file_overwrite?: number;
  file_suffix?: number;
  folder_skip?: number;
  folder_overwrite?: number;
  folder_suffix?: number;
  merge_folders?: number;
  merge_skip?: number;
  merge_overwrite?: number;
  merge_suffix?: number;
  merged_files?: number;
}): string {
  const overwrite = (stats.file_overwrite ?? 0) + (stats.folder_overwrite ?? 0);
  const skip = (stats.file_skip ?? 0) + (stats.folder_skip ?? 0) + (stats.merge_skip ?? 0);
  const suffix =
    (stats.file_suffix ?? 0) + (stats.folder_suffix ?? 0) + (stats.merge_suffix ?? 0);
  const merge = stats.merge_folders ?? 0;
  const moved = stats.merged_files ?? 0;
  return `覆盖 ${overwrite} · 跳过 ${skip} · 生成副本 ${suffix} · 合并 ${merge} 个文件夹（移入 ${moved} 个文件）`;
}

interface Props {
  operationId: string | null;
  onClose: () => void;
  onResolved: (progress: OperationProgress) => Promise<void>;
}

/** 冲突处理弹窗 + 覆盖二次确认弹窗。 */
export default function ConflictModal({ operationId, onClose, onResolved }: Props) {
  const [conflictView, setConflictView] = useState<ConflictView | null>(null);
  const [conflictChoices, setConflictChoices] = useState<Record<number, ConflictAction>>({});
  const [conflictChecked, setConflictChecked] = useState<number[]>([]);
  const [conflictLoading, setConflictLoading] = useState(false);
  const [overwriteConfirm, setOverwriteConfirm] = useState<{
    targets: ConflictItem[];
    folderOverwrite: boolean;
    choices: { seq: number; action: ConflictAction }[];
  } | null>(null);

  useEffect(() => {
    if (!operationId) {
      setConflictView(null);
      setOverwriteConfirm(null);
      return;
    }
    let cancelled = false;
    setConflictLoading(true);
    api
      .conflicts(operationId)
      .then((view) => {
        if (cancelled) return;
        const defaults: Record<number, ConflictAction> = {};
        for (const item of [...view.files, ...view.folders]) defaults[item.seq] = "skip";
        setConflictChoices(defaults);
        setConflictChecked([]);
        setConflictView(view);
      })
      .catch((error) => {
        if (!cancelled) {
          message.error(`读取冲突失败：${(error as Error).message}`);
          onClose();
        }
      })
      .finally(() => {
        if (!cancelled) setConflictLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [operationId, onClose]);

  const toggleConflictCheck = (seq: number, on: boolean) => {
    setConflictChecked((prev) => (on ? [...prev, seq] : prev.filter((item) => item !== seq)));
  };

  const applyConflictAction = (items: ConflictItem[], action: ConflictAction) => {
    const ids = items.map((item) => item.seq);
    const checkedSet = new Set(conflictChecked);
    const picked = ids.filter((id) => checkedSet.has(id));
    const scope = picked.length ? picked : ids;
    setConflictChoices((prev) => {
      const next = { ...prev };
      for (const id of scope) next[id] = action;
      return next;
    });
    message.success(`已把 ${scope.length} 项设为「${RESOLVE_LABELS[action] ?? action}」`);
  };

  const doResolve = async (
    choices: { seq: number; action: ConflictAction }[],
    confirmOverwrite = false,
  ) => {
    if (!conflictView) return;
    setConflictLoading(true);
    try {
      const result = await api.resolve(conflictView.operation_id, choices, confirmOverwrite);
      message.success(`冲突处理已提交：${statsText(result.resolution)}`);
      setConflictView(null);
      setOverwriteConfirm(null);
      const nextProgress = await api.progress(result.operation_id);
      await onResolved(nextProgress);
    } catch (error) {
      message.error(`处理冲突失败：${(error as Error).message}`);
    } finally {
      setConflictLoading(false);
    }
  };

  const submitConflicts = () => {
    if (!conflictView) return;
    const choices = [...conflictView.files, ...conflictView.folders].map((item) => ({
      seq: item.seq,
      action: (conflictChoices[item.seq] ?? "skip") as ConflictAction,
    }));
    const actionBySeq = new Map(choices.map((item) => [item.seq, item.action]));
    const risky = [...conflictView.files, ...conflictView.folders].filter((item) => {
      const action = actionBySeq.get(item.seq);
      return action === "overwrite" || action === "merge-overwrite";
    });
    const folderOverwrite = conflictView.folders.some(
      (item) => actionBySeq.get(item.seq) === "overwrite",
    );
    if (risky.length) {
      setOverwriteConfirm({ targets: risky, folderOverwrite, choices });
      return;
    }
    void doResolve(choices);
  };

  const checkedSet = new Set(conflictChecked);

  return (
    <>
      <Modal
        title={conflictView ? `处理冲突（共 ${conflictView.total} 项）` : "处理冲突"}
        open={Boolean(conflictView)}
        width={1060}
        maskClosable={false}
        onCancel={onClose}
        footer={[
          <Button key="later" onClick={onClose}>
            稍后处理
          </Button>,
          <Button key="go" type="primary" loading={conflictLoading} onClick={submitConflicts}>
            开始处理
          </Button>,
        ]}
      >
        {conflictView && (
          <Space direction="vertical" size={16} style={{ width: "100%" }}>
            <Alert
              type="warning"
              showIcon
              message="先选好处理方式再点「开始处理」。直接关闭不会执行任何覆盖，任务会停在「待处理冲突」。"
              description="同名项指相对位置和名字都相同；文件名按 Windows 习惯不区分大小写。已有作品文件夹、Season 文件夹正常复用，不算冲突。"
            />
            {conflictView.groups.map((group) => {
              const groupFiles = conflictView.files.filter(
                (item) => String(item.group_id ?? "") === group.id,
              );
              const groupFolders = conflictView.folders.filter(
                (item) => String(item.group_id ?? "") === group.id,
              );
              if (!groupFiles.length && !groupFolders.length) return null;
              return (
                <Card
                  key={group.id || "root"}
                  size="small"
                  title={`目录组：${group.name || "未命名"}`}
                >
                  {groupFiles.length > 0 && (
                    <Space direction="vertical" size={8} style={{ width: "100%" }}>
                      <Space wrap>
                        <Text strong>文件冲突（{groupFiles.length}）</Text>
                        <Text type="secondary">
                          批量按钮只作用于本组勾选项；没勾选时作用于本组全部文件冲突
                        </Text>
                      </Space>
                      <Space wrap>
                        {FILE_ACTION_OPTIONS.map((option) => (
                          <Button
                            size="small"
                            key={option.value}
                            onClick={() => applyConflictAction(groupFiles, option.value)}
                          >
                            本组文件统一：{option.label}
                          </Button>
                        ))}
                      </Space>
                      <Table
                        size="small"
                        rowKey="seq"
                        pagination={groupFiles.length > 8 ? { pageSize: 8, size: "small" } : false}
                        dataSource={groupFiles}
                        columns={[
                          {
                            title: "",
                            width: 40,
                            render: (_, item) => (
                              <Checkbox
                                checked={checkedSet.has(item.seq)}
                                onChange={(event) =>
                                  toggleConflictCheck(item.seq, event.target.checked)
                                }
                              />
                            ),
                          },
                          {
                            title: "源文件",
                            render: (_, item) => (
                              <div>
                                <div className="preview-name">{basename(item.original_path)}</div>
                                <div className="path-text">{item.original_path}</div>
                              </div>
                            ),
                          },
                          {
                            title: "目标（已存在）",
                            render: (_, item) => <div className="path-text">{item.target_path}</div>,
                          },
                          {
                            title: "处理方式",
                            width: 170,
                            render: (_, item) => (
                              <Select
                                size="small"
                                style={{ width: 156 }}
                                value={conflictChoices[item.seq] ?? "skip"}
                                options={FILE_ACTION_OPTIONS}
                                onChange={(value: ConflictAction) =>
                                  setConflictChoices((prev) => ({ ...prev, [item.seq]: value }))
                                }
                              />
                            ),
                          },
                        ]}
                      />
                    </Space>
                  )}

                  {groupFolders.length > 0 && (
                    <Space
                      direction="vertical"
                      size={8}
                      style={{ width: "100%", marginTop: groupFiles.length ? 12 : 0 }}
                    >
                      <Space wrap>
                        <Text strong>文件夹冲突（{groupFolders.length}）</Text>
                        <Text type="secondary">
                          「整体」会替换整个目标文件夹；「合并」只把内容搬进去，目标文件夹保留
                        </Text>
                      </Space>
                      <Space wrap>
                        {FOLDER_ACTION_OPTIONS.map((option) => (
                          <Button
                            size="small"
                            key={option.value}
                            onClick={() => applyConflictAction(groupFolders, option.value)}
                          >
                            本组文件夹统一：{option.label}
                          </Button>
                        ))}
                      </Space>
                      <Table
                        size="small"
                        rowKey="seq"
                        pagination={
                          groupFolders.length > 8 ? { pageSize: 8, size: "small" } : false
                        }
                        dataSource={groupFolders}
                        columns={[
                          {
                            title: "",
                            width: 40,
                            render: (_, item) => (
                              <Checkbox
                                checked={checkedSet.has(item.seq)}
                                onChange={(event) =>
                                  toggleConflictCheck(item.seq, event.target.checked)
                                }
                              />
                            ),
                          },
                          {
                            title: "源文件夹",
                            render: (_, item) => (
                              <div>
                                <div className="preview-name">{basename(item.original_path)}</div>
                                <div className="path-text">{item.original_path}</div>
                              </div>
                            ),
                          },
                          {
                            title: "目标（已存在）",
                            render: (_, item) => <div className="path-text">{item.target_path}</div>,
                          },
                          {
                            title: "处理方式",
                            width: 220,
                            render: (_, item) => (
                              <Select
                                size="small"
                                style={{ width: 206 }}
                                value={conflictChoices[item.seq] ?? "skip"}
                                options={FOLDER_ACTION_OPTIONS}
                                onChange={(value: ConflictAction) =>
                                  setConflictChoices((prev) => ({ ...prev, [item.seq]: value }))
                                }
                              />
                            ),
                          },
                        ]}
                      />
                    </Space>
                  )}
                </Card>
              );
            })}
          </Space>
        )}
      </Modal>

      <Modal
        title="覆盖会永久删除目标内容，撤销无法恢复"
        open={Boolean(overwriteConfirm)}
        onCancel={() => setOverwriteConfirm(null)}
        okText="确认覆盖"
        okButtonProps={{ danger: true, loading: conflictLoading }}
        onOk={() => overwriteConfirm && void doResolve(overwriteConfirm.choices, true)}
      >
        {overwriteConfirm && (
          <Space direction="vertical" size={10} style={{ width: "100%" }}>
            <Alert
              type="error"
              showIcon
              message={`本次会永久删除 ${overwriteConfirm.targets.length} 处目标内容`}
              description="删除后即使点「撤销」，这些被删掉的原内容也无法恢复。请确认这些目标确实是不需要的旧文件。"
            />
            {overwriteConfirm.folderOverwrite && (
              <Alert
                type="error"
                showIcon
                message="其中包含「整个文件夹覆盖」"
                description="会删除整个目标文件夹以及它里面的全部内容，只保留你这次搬过去的新文件夹。"
              />
            )}
            <div style={{ maxHeight: 200, overflow: "auto" }}>
              {overwriteConfirm.targets.slice(0, 30).map((item) => (
                <div key={item.seq} className="path-text">
                  {item.target_path}
                </div>
              ))}
              {overwriteConfirm.targets.length > 30 && (
                <div className="path-text">……还有 {overwriteConfirm.targets.length - 30} 处</div>
              )}
            </div>
          </Space>
        )}
      </Modal>
    </>
  );
}
