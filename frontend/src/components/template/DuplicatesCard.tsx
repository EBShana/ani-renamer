import { useState } from "react";
import { Alert, Button, Card, Checkbox, Space, Tag, Typography, message } from "antd";
import { api } from "../../api";
import type { DuplicateGroup } from "../../types";

const { Text } = Typography;

interface Props {
  scanId?: string;
  duplicates: DuplicateGroup[];
  onDecisionSaved: () => void;
  onAddTemplateVariable: (group: DuplicateGroup, key: "resolution" | "group" | "edition") => void;
}

/** 预览里的重复集处理卡片，独立管理各组勾选状态。 */
export default function DuplicatesCard({
  scanId,
  duplicates,
  onDecisionSaved,
  onAddTemplateVariable,
}: Props) {
  const [duplicateChecked, setDuplicateChecked] = useState<Record<string, string[]>>({});

  if (!duplicates.length) return null;

  const decideDuplicate = async (
    key: string,
    action: "exclude" | "keep" | "keep_all" | "reset",
  ) => {
    if (!scanId) return;
    const fileIds = duplicateChecked[key] ?? [];
    if ((action === "exclude" || action === "keep") && !fileIds.length) {
      message.warning(
        action === "exclude" ? "请先勾选要排除的文件" : "请先勾选要保留的文件（例如修正版 v2）",
      );
      return;
    }
    try {
      await api.duplicateDecision({
        scan_id: scanId,
        key,
        action,
        file_ids: fileIds,
      });
      message.success(
        action === "keep_all"
          ? "已选择全部保留，请在模板里加入能区分版本的变量"
          : action === "reset"
            ? "已撤销这组重复集的选择"
            : "重复集处理已保存",
      );
      setDuplicateChecked((prev) => ({ ...prev, [key]: [] }));
      onDecisionSaved();
    } catch (error) {
      message.error(`保存重复集选择失败：${(error as Error).message}`);
    }
  };

  return (
    <Card
      size="small"
      title={`重复集提示（${duplicates.length} 组）`}
      style={{ marginBottom: 12, borderColor: "#ff4d4f" }}
    >
      <Space direction="vertical" size={12} style={{ width: "100%" }}>
        <Text type="secondary" style={{ fontSize: 12 }}>
          同一个作品、同一季、同一集出现多个文件。勾选后选择「排除勾选的」或「只保留勾选的」；
          如果只是同集多版本想分别保留，选「全部保留」并在模板里加入能区分的变量（例如{" "}
          {"{version}、{resolution}"}）。
          未处理时这组会阻止执行，不会自动当成两集，也不会静默覆盖。
        </Text>
        {duplicates.map((group) => {
          const checked = duplicateChecked[group.key] ?? [];
          return (
            <Card
              key={group.key}
              size="small"
              type="inner"
              title={
                <Space wrap>
                  <Text strong>
                    {group.title}
                    {group.year ? `（${group.year}）` : ""}
                  </Text>
                  <Tag color="red">
                    S{String(group.season).padStart(2, "0")}E
                    {String(group.episode).padStart(2, "0")}
                  </Tag>
                  <Tag color={group.kind === "parse_error" ? "orange" : "volcano"}>
                    {group.kind_label}
                  </Tag>
                  {group.decision ? (
                    <Tag color="green">
                      已选择：
                      {group.decision.action === "keep_all"
                        ? "全部保留"
                        : group.decision.action === "exclude"
                          ? "排除勾选项"
                          : "只保留勾选项"}
                    </Tag>
                  ) : (
                    <Tag color="red">未处理（会阻止执行）</Tag>
                  )}
                </Space>
              }
              extra={
                group.decision && (
                  <Button size="small" onClick={() => void decideDuplicate(group.key, "reset")}>
                    重新选择
                  </Button>
                )
              }
            >
              <Space direction="vertical" size={8} style={{ width: "100%" }}>
                <Text type="secondary">{group.reason}</Text>
                {(group.kind === "multi_version" || group.kind === "multi_source") && (
                  <Alert
                    type="info"
                    showIcon
                    message={
                      group.kind === "multi_version"
                        ? "这可能是同一集的不同版本（例如剪辑版或画质不同），建议在正片模板里加入 {edition}、{resolution} 或 {group}，让它们生成不同的名字。"
                        : "这些文件可能来自不同来源或不同发布组，建议在正片模板里加入 {group} 或 {resolution} 来区分。"
                    }
                    description="点下面的按钮会把变量加到正片模板末尾（只改当前草稿，不会自动保存）并立即重新生成预览。如果预览还提示「重复集」，再点这组里的「全部保留（我自己在模板里区分）」让它放行。"
                    action={
                      <Space direction="vertical">
                        {group.files.some((item) => item.edition) && (
                          <Button
                            size="small"
                            type="primary"
                            onClick={() => onAddTemplateVariable(group, "edition")}
                          >
                            加入 {"{edition}"}
                          </Button>
                        )}
                        <Button
                          size="small"
                          onClick={() => onAddTemplateVariable(group, "resolution")}
                        >
                          加入 {"{resolution}"}
                        </Button>
                        <Button size="small" onClick={() => onAddTemplateVariable(group, "group")}>
                          加入 {"{group}"}
                        </Button>
                      </Space>
                    }
                  />
                )}
                {group.files.map((file) => (
                  <Checkbox
                    key={file.file_id}
                    checked={checked.includes(file.file_id) || file.excluded}
                    disabled={Boolean(group.decision) && file.excluded}
                    onChange={(event) => {
                      const next = event.target.checked
                        ? [...checked, file.file_id]
                        : checked.filter((id) => id !== file.file_id);
                      setDuplicateChecked((prev) => ({ ...prev, [group.key]: next }));
                    }}
                  >
                    <span className="preview-name">{file.filename}</span>
                    <span className="path-text" style={{ marginLeft: 8 }}>
                      {file.rel_path}
                    </span>
                    {file.version && <Tag style={{ marginLeft: 8 }}>v{file.version}</Tag>}
                    {file.edition && (
                      <Tag color="geekblue" style={{ marginLeft: 8 }}>
                        {file.edition}
                      </Tag>
                    )}
                    {file.resolution && <Tag style={{ marginLeft: 8 }}>{file.resolution}</Tag>}
                    {file.excluded && (
                      <Tag color="default" style={{ marginLeft: 8 }}>
                        已排除
                      </Tag>
                    )}
                  </Checkbox>
                ))}
                <Space wrap>
                  <Button
                    size="small"
                    disabled={Boolean(group.decision)}
                    onClick={() => void decideDuplicate(group.key, "exclude")}
                  >
                    排除勾选的（其余保留）
                  </Button>
                  <Button
                    size="small"
                    disabled={Boolean(group.decision)}
                    onClick={() => void decideDuplicate(group.key, "keep")}
                  >
                    只保留勾选的（其余排除，可用于保留修正版 v2）
                  </Button>
                  <Button
                    size="small"
                    disabled={Boolean(group.decision)}
                    onClick={() => void decideDuplicate(group.key, "keep_all")}
                  >
                    全部保留（我自己在模板里区分）
                  </Button>
                </Space>
              </Space>
            </Card>
          );
        })}
      </Space>
    </Card>
  );
}
