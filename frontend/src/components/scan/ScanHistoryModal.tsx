import { useEffect, useState } from "react";
import { Alert, Button, List, Modal, Popconfirm, message } from "antd";
import { api } from "../../api";
import type { ScanPayload, ScanRecord } from "../../types";

interface Props {
  open: boolean;
  onClose: () => void;
  onRestored: (payload: ScanPayload) => void;
}

/** 历史扫描记录弹窗（恢复 / 删除）。 */
export default function ScanHistoryModal({ open, onClose, onRestored }: Props) {
  const [history, setHistory] = useState<ScanRecord[]>([]);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setLoading(true);
    api
      .scans()
      .then((result) => {
        if (!cancelled) setHistory(result.scans);
      })
      .catch((error) => {
        if (!cancelled) message.error(`读取历史扫描失败：${(error as Error).message}`);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open]);

  const restoreHistory = async (record: ScanRecord) => {
    try {
      const payload = await api.getScan(record.scan_id);
      onRestored(payload);
      onClose();
      message.success(
        payload.restored
          ? "已恢复上次的扫描结果，可能已经过时，建议先点「核对当前清单」"
          : "已恢复扫描结果",
      );
    } catch (error) {
      message.error(`恢复失败：${(error as Error).message}`);
    }
  };

  const removeHistory = async (record: ScanRecord) => {
    try {
      await api.deleteScan(record.scan_id);
      setHistory((prev) => prev.filter((item) => item.scan_id !== record.scan_id));
      message.success("已删除这条扫描记录");
    } catch (error) {
      message.error(`删除失败：${(error as Error).message}`);
    }
  };

  return (
    <Modal
      title="历史扫描（最近 10 次，超过 14 天自动清理）"
      open={open}
      onCancel={onClose}
      footer={null}
      width={620}
    >
      <Alert
        type="info"
        showIcon
        message="扫描结果保存在数据库里，容器重启后还能恢复；删除后不可找回。"
        style={{ marginBottom: 12 }}
      />
      <List
        loading={loading}
        dataSource={history}
        locale={{ emptyText: "还没有保存的扫描记录" }}
        renderItem={(record) => (
          <List.Item
            actions={[
              <Button key="restore" size="small" onClick={() => void restoreHistory(record)}>
                恢复
              </Button>,
              <Popconfirm
                key="delete"
                title="删除这条扫描记录？"
                onConfirm={() => void removeHistory(record)}
              >
                <Button size="small" danger>
                  删除
                </Button>
              </Popconfirm>,
            ]}
          >
            <List.Item.Meta
              title={`${record.file_count} 个文件`}
              description={`扫描于 ${new Date(record.created_at).toLocaleString()}`}
            />
          </List.Item>
        )}
      />
    </Modal>
  );
}
