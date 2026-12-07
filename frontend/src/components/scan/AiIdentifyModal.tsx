import { useEffect, useState } from "react";
import { Alert, Button, Checkbox, Empty, Modal, Space, Tag, Typography, message } from "antd";
import { api } from "../../api";
import type { AiIdentifySuggestion } from "../../types";

const { Text } = Typography;

interface Props {
  open: boolean;
  scanId?: string;
  suggestions: AiIdentifySuggestion[];
  note: string;
  onClose: () => void;
  onApplied: () => Promise<void>;
}

/** 扫描页的「AI 辅助识别（建议）」确认弹窗。 */
export default function AiIdentifyModal({
  open,
  scanId,
  suggestions,
  note,
  onClose,
  onApplied,
}: Props) {
  const [checked, setChecked] = useState<string[]>([]);
  const [remember, setRemember] = useState(true);
  const [applying, setApplying] = useState(false);

  useEffect(() => {
    if (open) {
      setChecked(suggestions.map((item) => item.file_id));
    }
  }, [open, suggestions]);

  const applyAiIdentify = async () => {
    if (!scanId) return;
    const checkedSet = new Set(checked);
    const picked = suggestions.filter((item) => checkedSet.has(item.file_id));
    if (!picked.length) {
      message.warning("请先勾选要确认的建议");
      return;
    }
    setApplying(true);
    try {
      const result = await api.aiIdentifyApply({
        scan_id: scanId,
        remember_alias: remember,
        items: picked.map((item) => ({
          file_ids: [item.file_id],
          title: item.title,
          year: item.year,
          season: item.season,
          episode: item.episode,
          kind: item.kind,
          segment: item.segment,
          remember_alias: remember,
        })),
      });
      message.success(
        `已确认 ${result.applied} 个文件${result.remembered ? `，记住了 ${result.remembered} 个写法` : ""}`,
      );
      onClose();
      await onApplied();
    } catch (error) {
      message.error(`确认 AI 建议失败：${(error as Error).message}`);
    } finally {
      setApplying(false);
    }
  };

  const checkedSet = new Set(checked);

  return (
    <Modal
      title="AI 辅助识别（建议）"
      open={open}
      width={760}
      onCancel={onClose}
      footer={
        <Space>
          <Checkbox checked={remember} onChange={(event) => setRemember(event.target.checked)}>
            记住这些写法（别名），下次自动复用
          </Checkbox>
          <Button onClick={onClose}>取消</Button>
          <Button type="primary" loading={applying} onClick={() => void applyAiIdentify()}>
            确认勾选的建议
          </Button>
        </Space>
      }
    >
      <Space direction="vertical" size={8} style={{ width: "100%" }}>
        <Alert
          type="warning"
          showIcon
          message="AI 只给建议，确认后才会写入；未确认的不会保存。只发送文件名和目录名，不发送文件内容。"
        />
        {note && <Text type="secondary">{note}</Text>}
        {suggestions.length === 0 ? (
          <Empty description="AI 没有给出建议" />
        ) : (
          <div style={{ maxHeight: 440, overflowY: "auto" }}>
            {suggestions.map((item) => (
              <div
                key={item.file_id}
                style={{
                  display: "flex",
                  gap: 8,
                  padding: "8px 0",
                  borderBottom: "1px solid var(--ani-border)",
                }}
              >
                <Checkbox
                  checked={checkedSet.has(item.file_id)}
                  onChange={(event) =>
                    setChecked((prev) =>
                      event.target.checked
                        ? [...prev, item.file_id]
                        : prev.filter((id) => id !== item.file_id),
                    )
                  }
                />
                <div style={{ flex: 1 }}>
                  <div className="preview-name">{item.filename}</div>
                  <Space wrap size={4} style={{ marginTop: 4 }}>
                    <Tag color="purple">来自 AI</Tag>
                    <Text strong>{item.title}</Text>
                    {item.year != null && <Text type="secondary">({item.year})</Text>}
                    {item.kind === "special" && <Tag>特典</Tag>}
                    {item.kind === "movie" && <Tag>剧场版</Tag>}
                    {item.kind !== "movie" && item.season != null && item.episode != null && (
                      <Tag>
                        {`S${String(item.season).padStart(2, "0")}E${String(item.episode).padStart(2, "0")}`}
                      </Tag>
                    )}
                    {Object.entries(item.tags || {}).map(([key, value]) => (
                      <Tag key={key}>
                        {key}: {String(value)}
                      </Tag>
                    ))}
                  </Space>
                  {item.reason && (
                    <div>
                      <Text type="secondary" style={{ fontSize: 12 }}>
                        判断依据：{item.reason}
                      </Text>
                    </div>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </Space>
    </Modal>
  );
}
