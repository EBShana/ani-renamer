import { useEffect, useState } from "react";
import { Alert, Button, Input, Modal, Space, Tag, Typography, message } from "antd";
import { api } from "../../api";
import type { GateResult, NamingPreset, QueueEntry, ScanPayload } from "../../types";

const { Text } = Typography;

interface Props {
  open: boolean;
  scan: ScanPayload | null;
  draft: NamingPreset | null;
  selectedEntries: QueueEntry[];
  onClose: () => void;
  onGoMatch: () => void;
  onGoSettings: () => void;
  onStarted: (operationId?: string) => Promise<void>;
}

/** 自动执行门槛检查与一次性人工授权弹窗。 */
export default function AutoExecuteModal({
  open,
  scan,
  draft,
  selectedEntries,
  onClose,
  onGoMatch,
  onGoSettings,
  onStarted,
}: Props) {
  const [loading, setLoading] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [runId, setRunId] = useState("");
  const [enabled, setEnabled] = useState(false);
  const [gate, setGate] = useState<GateResult | null>(null);
  const [risk, setRisk] = useState<{ version: string; text: string } | null>(null);
  const [confirmedBy, setConfirmedBy] = useState("");

  const refreshGate = async (id: string) => {
    const result = await api.gateCheck(id);
    setGate(result.gate);
  };

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setLoading(true);
    setGate(null);
    setConfirmedBy("");
    (async () => {
      try {
        const current = await api.currentRun();
        if (cancelled) return;
        if (!current.run) {
          message.error("还没有本次运行记录，请先扫描并生成预览");
          onClose();
          return;
        }
        setRunId(current.run.id);
        const state = await api.autoExecuteState(current.run.id);
        if (cancelled) return;
        setEnabled(state.enabled);
        setRisk(state.risk);
        await refreshGate(current.run.id);
      } catch (error) {
        if (!cancelled) {
          message.error(`读取门槛结果失败：${(error as Error).message}`);
          onClose();
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [open, onClose]);

  const gateFix = (checkId: string) => {
    onClose();
    if (checkId === "unassigned_clear" || checkId === "season_clear") {
      onGoMatch();
      return;
    }
    document.getElementById("sec-preview")?.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  const confirmAutoExecute = async () => {
    if (!runId || !scan || !draft) return;
    const name = confirmedBy.trim();
    if (!name) {
      message.warning("请填写确认人");
      return;
    }
    if (!selectedEntries.length) {
      message.warning("请先勾选要执行的条目");
      return;
    }
    setSubmitting(true);
    try {
      const auth = await api.authorizeAutoExecute(runId, name);
      const authorizationId = auth.authorization?.id;
      if (!authorizationId) throw new Error("没有拿到授权编号");
      const selectedFileIds = selectedEntries.flatMap((entry) =>
        entry.is_folder ? [] : entry.file_ids,
      );
      const selectedFolderIds = selectedEntries
        .filter((entry) => entry.is_folder)
        .map((entry) => entry.folder_key || "");
      const result = await api.autoExecute(runId, {
        authorization_id: authorizationId,
        scan_id: scan.scan_id,
        naming_preset_id: draft.id,
        templates: draft.templates,
        file_ids: selectedFileIds,
        folder_ids: selectedFolderIds,
        confirm_risks: true,
      });
      if (result.auto_execute?.started) {
        message.success("已授权并开始自动执行；这条授权已经使用，不能再用。");
        setConfirmedBy("");
        onClose();
        await onStarted(result.operation_id ?? undefined);
      } else {
        message.warning(
          result.auto_execute?.message || result.message || "执行没有启动，授权未被使用",
        );
        await refreshGate(runId);
      }
    } catch (error) {
      message.error(`自动执行失败：${(error as Error).message}`);
      await refreshGate(runId).catch(() => undefined);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Modal
      title="自动执行授权"
      open={open}
      width={680}
      onCancel={onClose}
      styles={{ body: { maxHeight: "calc(100vh - 260px)", overflowY: "auto", paddingRight: 8 } }}
      footer={
        <Space wrap>
          <Button onClick={onClose}>关闭</Button>
          {runId && (
            <Button
              loading={loading}
              onClick={() => void refreshGate(runId).catch(() => undefined)}
            >
              重新检查
            </Button>
          )}
          {!enabled && (
            <Button
              type="primary"
              onClick={() => {
                onClose();
                onGoSettings();
              }}
            >
              去设置里打开开关
            </Button>
          )}
          {enabled && gate?.passed && (
            <Button
              type="primary"
              loading={submitting}
              disabled={!confirmedBy.trim() || !selectedEntries.length}
              onClick={() => void confirmAutoExecute()}
            >
              确认授权并自动执行
            </Button>
          )}
        </Space>
      }
    >
      <Space direction="vertical" size={12} style={{ width: "100%" }}>
        {!enabled && (
          <Alert
            type="warning"
            showIcon
            message="自动执行开关未开启（默认关闭）"
            description="请到「设置」页的「自动执行」卡片里打开开关并保存。打开后每次执行仍要单独授权。"
          />
        )}
        <Text type="secondary">
          门槛必须四项全绿才能授权；任何一项未通过都只显示问题，不提供授权按钮，也没有强制跳过。
        </Text>
        {loading && <Text type="secondary">正在检查门槛...</Text>}
        {gate && (
          <>
            <Alert
              type={gate.passed ? "success" : "error"}
              showIcon
              message={gate.passed ? "四项检查全部通过" : gate.summary}
              description={`检查时间：${gate.checked_at.replace("T", " ").slice(0, 19)}`}
            />
            <Space direction="vertical" size={8} style={{ width: "100%" }}>
              {gate.checks.map((check) => (
                <div
                  key={check.id}
                  style={{
                    border: "1px solid var(--ani-border, #f0f0f0)",
                    borderRadius: 8,
                    padding: "8px 12px",
                  }}
                >
                  <Space wrap>
                    <Tag color={check.passed ? "green" : "red"}>
                      {check.passed ? "通过" : "未通过"}
                    </Tag>
                    <Text strong>{check.label}</Text>
                    {!check.passed && (
                      <Button size="small" type="link" onClick={() => gateFix(check.id)}>
                        去处理
                      </Button>
                    )}
                  </Space>
                  {!check.passed && (
                    <div style={{ marginTop: 4 }}>
                      <Text type="secondary" style={{ fontSize: 12 }}>
                        {check.reason || "还有未处理的问题"}
                      </Text>
                      {check.issues.slice(0, 3).map((issue) => (
                        <div key={`${issue.kind}-${issue.ref_id}`} className="path-text">
                          {issue.title || issue.ref_id}
                          {issue.reason ? `：${issue.reason}` : ""}
                        </div>
                      ))}
                      {check.issues.length > 3 && (
                        <Text type="secondary" style={{ fontSize: 12 }}>
                          还有 {check.issues.length - 3} 条，去对应页面处理
                        </Text>
                      )}
                    </div>
                  )}
                </div>
              ))}
            </Space>
          </>
        )}
        {risk && (
          <Alert
            type="warning"
            showIcon
            message={`授权前请确认风险（文案版本 ${risk.version}）`}
            description={risk.text}
          />
        )}
        {enabled && gate?.passed && (
          <>
            <div>
              <div style={{ fontWeight: 500, marginBottom: 4 }}>确认人（会写进授权记录）</div>
              <Input
                value={confirmedBy}
                maxLength={40}
                placeholder="例如：家里的 NAS 管理员"
                onChange={(event) => setConfirmedBy(event.target.value)}
              />
            </div>
            <Alert
              type="info"
              showIcon
              message="本次授权只能使用一次"
              description="点「确认授权并自动执行」后立即开始执行，这条授权马上失效；以后再执行必须重新授权。"
            />
            <Text type="secondary">当前已勾选 {selectedEntries.length} 个条目。</Text>
          </>
        )}
      </Space>
    </Modal>
  );
}
