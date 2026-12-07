import { useEffect, useMemo, useState } from "react";
import { Alert, Button, Card, Modal, Select, Space, Tag, Tooltip, Typography, message } from "antd";
import { RobotOutlined } from "@ant-design/icons";
import { api } from "../../api";
import type { AiStatus, MatchGroup, SeasonPlanCluster } from "../../types";

const { Text } = Typography;

interface Props {
  scanId: string;
  cluster: SeasonPlanCluster | null;
  aiStatus: AiStatus | null;
  onClose: () => void;
  onApplied: (groups: MatchGroup[]) => Promise<void>;
}

/** 多组指向同一部作品时的季号分配弹窗（支持本地线索 / AI 建议 / 撞集检测）。 */
export default function SeasonPlanModal({
  scanId,
  cluster,
  aiStatus,
  onClose,
  onApplied,
}: Props) {
  const [planChoices, setPlanChoices] = useState<Record<string, number | undefined>>({});
  const [planNotes, setPlanNotes] = useState<Record<string, string>>({});
  const [planAiLoading, setPlanAiLoading] = useState(false);
  const [planApplying, setPlanApplying] = useState(false);

  useEffect(() => {
    if (!cluster) return;
    const choices: Record<string, number | undefined> = {};
    for (const group of cluster.groups) {
      if (group.manual) continue;
      choices[group.group_id] = group.proposed_season ?? undefined;
    }
    setPlanChoices(choices);
    setPlanNotes({});
  }, [cluster]);

  const planCollisions = useMemo(() => {
    if (!cluster) return [];
    const bucket = new Map<string, { season: number; episode: number; titles: Set<string> }>();
    for (const group of cluster.groups) {
      const season = group.manual
        ? group.season_choice ?? group.current_season
        : planChoices[group.group_id] ?? group.current_season;
      for (const episode of group.episodes) {
        const key = `${season}:${episode}`;
        const entry = bucket.get(key) ?? { season, episode, titles: new Set<string>() };
        entry.titles.add(group.title);
        bucket.set(key, entry);
      }
    }
    return [...bucket.values()]
      .filter((item) => item.titles.size > 1)
      .map((item) => ({ season: item.season, episode: item.episode, groups: [...item.titles] }))
      .sort((a, b) => a.season - b.season || a.episode - b.episode);
  }, [cluster, planChoices]);

  const runPlanAi = async () => {
    if (!cluster) return;
    if (!aiStatus?.configured) {
      message.warning(aiStatus?.message ?? "AI 辅助还没配置，请先到设置页填写");
      return;
    }
    setPlanAiLoading(true);
    const choices = { ...planChoices };
    const notes = { ...planNotes };
    try {
      for (const group of cluster.groups) {
        if (group.manual) continue;
        try {
          const result = await api.aiSeasonSuggest({
            scan_id: scanId,
            work_id: group.group_id,
            title: cluster.name || group.title,
            year: group.year,
            seasons: cluster.seasons,
          });
          if (result.season !== null) {
            choices[group.group_id] = result.season;
            notes[group.group_id] = `AI 建议第 ${result.season} 季${
              result.reason ? `：${result.reason}` : ""
            }，确认后才会生效`;
          } else {
            notes[group.group_id] = result.message || "AI 没能确定季号，请手动选择";
          }
        } catch (error) {
          notes[group.group_id] = `AI 判断失败：${(error as Error).message}`;
        }
      }
      setPlanChoices(choices);
      setPlanNotes(notes);
    } finally {
      setPlanAiLoading(false);
    }
  };

  const applySeasonPlan = async () => {
    if (!cluster) return;
    const pending = cluster.groups.filter(
      (group) =>
        !group.manual &&
        planChoices[group.group_id] !== undefined &&
        planChoices[group.group_id] !== group.season_choice,
    );
    if (!pending.length) {
      message.info("没有需要分配的季号：可以先用 AI 判断或手动选择");
      return;
    }
    setPlanApplying(true);
    const failures: string[] = [];
    let latestGroups: MatchGroup[] | null = null;
    let done = 0;
    try {
      for (const group of pending) {
        const season = planChoices[group.group_id];
        if (season === undefined) continue;
        try {
          const result = await api.matchSeason({
            scan_id: scanId,
            group_id: group.group_id,
            season,
          });
          latestGroups = result.groups;
          done += 1;
        } catch (error) {
          failures.push(`${group.title}：${(error as Error).message}`);
        }
      }
      if (latestGroups) {
        await onApplied(latestGroups);
      }
      onClose();
      if (failures.length) {
        message.warning(`已分配 ${done} 组，${failures.length} 组失败：${failures.join("；")}`);
      } else {
        message.success(`已为 ${done} 组分配季号`);
      }
    } finally {
      setPlanApplying(false);
    }
  };

  return (
    <Modal
      title={cluster ? `分配季号「${cluster.name}」` : "分配季号"}
      open={Boolean(cluster)}
      width={780}
      onCancel={onClose}
      footer={[
        <Tooltip
          key="ai"
          title={
            !aiStatus
              ? "AI 状态加载中"
              : !aiStatus.configured
                ? aiStatus.message
                : "只发送作品名、季名和集号给 AI，建议不会自动生效"
          }
        >
          <Button
            icon={<RobotOutlined />}
            loading={planAiLoading}
            disabled={!aiStatus?.configured}
            onClick={() => void runPlanAi()}
          >
            用 AI 判断
          </Button>
        </Tooltip>,
        <Button key="cancel" onClick={onClose}>
          取消
        </Button>,
        <Button
          key="ok"
          type="primary"
          loading={planApplying}
          onClick={() => void applySeasonPlan()}
        >
          确认分配
        </Button>,
      ]}
    >
      {cluster && (
        <Space direction="vertical" size={12} style={{ width: "100%" }}>
          <Alert
            type="info"
            showIcon
            message="先看目录名/文件名里的季号线索，有就直接采用"
            description="没有明确线索的组不会按目录顺序硬排。可以点下方「用 AI 判断」拿建议，或直接手动选择；只有点「确认分配」后才会保存。"
          />
          <Text type="secondary" style={{ fontSize: 12 }}>
            TMDB 季列表：
            {cluster.seasons
              .map((item) => `第 ${item.season_number} 季（${item.episode_count} 集）`)
              .join("、")}
          </Text>
          {cluster.manual.length > 0 && (
            <Alert
              type="warning"
              showIcon
              message={`有 ${cluster.manual.length} 组已经手动设置过季号，不会被这次分配覆盖`}
              description={cluster.manual
                .map((item) => `${item.title}：${item.message}`)
                .join("；")}
            />
          )}
          {cluster.groups.map((group) => (
            <Card key={group.group_id} size="small" styles={{ body: { padding: 12 } }}>
              <Space direction="vertical" size={6} style={{ width: "100%" }}>
                <Space wrap size={6}>
                  <Text strong>{group.title}</Text>
                  {group.year != null && <Text type="secondary">({group.year})</Text>}
                  <Tag>
                    当前第{" "}
                    {group.manual ? group.season_choice ?? group.current_season : group.current_season}{" "}
                    季
                  </Tag>
                  {group.manual && <Tag color="blue">已手动设置，不覆盖</Tag>}
                  {group.action === "assign" && group.proposed_season != null && (
                    <Tag color="green">建议第 {group.proposed_season} 季</Tag>
                  )}
                  {group.action === "conflict" && <Tag color="red">季号撞车</Tag>}
                  {group.action === "invalid_clue" && <Tag color="orange">线索对不上</Tag>}
                </Space>
                {group.reason && (
                  <Text type="secondary" style={{ fontSize: 12 }}>
                    {group.reason}
                  </Text>
                )}
                {group.message && group.action !== "keep_manual" && (
                  <Text
                    type={group.action === "unresolved" ? "secondary" : "warning"}
                    style={{ fontSize: 12 }}
                  >
                    {group.message}
                  </Text>
                )}
                {!group.manual && (
                  <Space wrap size={6}>
                    <Text style={{ fontSize: 12 }}>这一组用：</Text>
                    <Select
                      size="small"
                      style={{ width: 260 }}
                      allowClear
                      value={planChoices[group.group_id]}
                      placeholder="保持不变"
                      onChange={(value) => {
                        setPlanChoices((prev) => ({
                          ...prev,
                          [group.group_id]: value ?? undefined,
                        }));
                        setPlanNotes((prev) => {
                          const next = { ...prev };
                          delete next[group.group_id];
                          return next;
                        });
                      }}
                      options={cluster.seasons.map((item) => ({
                        value: item.season_number,
                        label: `第 ${item.season_number} 季${
                          item.name ? ` · ${item.name}` : ""
                        } · ${item.episode_count} 集`,
                      }))}
                    />
                    {planNotes[group.group_id] && (
                      <Text type="secondary" style={{ fontSize: 12 }}>
                        {planNotes[group.group_id]}
                      </Text>
                    )}
                  </Space>
                )}
              </Space>
            </Card>
          ))}
          {planCollisions.length > 0 ? (
            <Alert
              type="warning"
              showIcon
              message={`按当前选择，还有 ${planCollisions.length} 处会撞在一起`}
              description={
                <div>
                  {planCollisions.slice(0, 8).map((item) => (
                    <div key={`${item.season}-${item.episode}`}>
                      第 {item.season} 季第 {item.episode} 集：「{item.groups.join("」和「")}」
                    </div>
                  ))}
                  {planCollisions.length > 8 && (
                    <div>……还有 {planCollisions.length - 8} 处</div>
                  )}
                </div>
              }
            />
          ) : (
            <Alert type="success" showIcon message="按当前选择，各组季号不会撞在一起" />
          )}
        </Space>
      )}
    </Modal>
  );
}
