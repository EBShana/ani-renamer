import type { CSSProperties } from "react";
import { Checkbox, Collapse, Divider, Input, InputNumber, Select, Space, Typography } from "antd";

const { Text } = Typography;

interface Props {
  configValues: Record<string, unknown>;
  onUpdateConfig: (patch: Record<string, unknown>) => void;
}

const gridStyle: CSSProperties = {
  display: "grid",
  gridTemplateColumns: "repeat(auto-fill, minmax(320px, 1fr))",
  gap: "10px 24px",
  alignItems: "center",
};

const rowStyle: CSSProperties = {
  display: "flex",
  alignItems: "center",
  justifyContent: "space-between",
  gap: 10,
  flexWrap: "wrap",
};

const labelStyle: CSSProperties = {
  minWidth: 120,
  flex: "0 0 auto",
  fontSize: 13,
};

const controlStyle: CSSProperties = {
  flex: "1 1 180px",
  maxWidth: 280,
};

/** 命名与目录摆放选项（随命名预设保存）。 */
export default function NamingOptionsPanel({ configValues, onUpdateConfig }: Props) {
  return (
    <>
      <Divider style={{ margin: "12px 0 10px" }}>
        <Text type="secondary" style={{ fontSize: 12 }}>
          命名选项（随命名预设保存）
        </Text>
      </Divider>
      <Space direction="vertical" size={10} style={{ width: "100%" }}>
        <div style={gridStyle}>
          <div style={rowStyle}>
            <Text type="secondary" style={labelStyle}>
              特典目录名
            </Text>
            <Input
              key={`specials-${String(configValues["naming.specials_dir"])}`}
              style={controlStyle}
              placeholder="默认 Season 00"
              defaultValue={String(configValues["naming.specials_dir"] ?? "Season 00")}
              onBlur={(event) => onUpdateConfig({ "naming.specials_dir": event.target.value })}
              onPressEnter={(event) => (event.target as HTMLInputElement).blur()}
            />
          </div>
          <div style={rowStyle}>
            <Text type="secondary" style={labelStyle}>
              电影目录布局
            </Text>
            <Select
              style={controlStyle}
              value={String(configValues["naming.movie_layout"] ?? "folder")}
              onChange={(value) => onUpdateConfig({ "naming.movie_layout": value })}
              options={[
                { value: "folder", label: "放在作品文件夹内" },
                { value: "special", label: "放进特典季目录" },
              ]}
            />
          </div>
          <div style={rowStyle}>
            <Text type="secondary" style={labelStyle}>
              特典视频处理
            </Text>
            <Select
              style={controlStyle}
              value={String(configValues["execution.special_video_policy"] ?? "root")}
              onChange={(value) => onUpdateConfig({ "execution.special_video_policy": value })}
              options={[
                { value: "root", label: "整目录带走（内部不改名）" },
                { value: "season", label: "进 Season 00 按特典模板改名" },
              ]}
            />
          </div>
          <Checkbox
            checked={Boolean(configValues["naming.preserve_structure"])}
            onChange={(event) =>
              onUpdateConfig({ "naming.preserve_structure": event.target.checked })
            }
          >
            保留原目录结构（只重命名文件，不生成作品和季目录）
          </Checkbox>
          <Checkbox
            checked={configValues["naming.auto_episode_padding"] !== false}
            onChange={(event) =>
              onUpdateConfig({ "naming.auto_episode_padding": event.target.checked })
            }
          >
            集号位数自动对齐（同季 ≥100 集时自动用 E001 等三/四位数）
          </Checkbox>
        </div>

        <Collapse
          ghost
          size="small"
          items={[
            {
              key: "more-naming",
              label: <Text type="secondary">更多命名选项</Text>,
              children: (
                <div style={gridStyle}>
                  <div style={rowStyle}>
                    <Text type="secondary" style={labelStyle}>
                      字幕处理方式
                    </Text>
                    <Select
                      style={controlStyle}
                      value={String(configValues["naming.subtitle_mode"] ?? "follow")}
                      onChange={(value) => onUpdateConfig({ "naming.subtitle_mode": value })}
                      options={[
                        { value: "follow", label: "跟随视频重命名（保留语言后缀）" },
                        { value: "keep", label: "保持原字幕文件名" },
                      ]}
                    />
                  </div>
                  <div style={rowStyle}>
                    <Text type="secondary" style={labelStyle}>
                      自动补全扩展名
                    </Text>
                    <Checkbox
                      style={{ flex: "1 1 190px", maxWidth: 280 }}
                      checked={Boolean(configValues["naming.auto_append_ext"])}
                      onChange={(event) =>
                        onUpdateConfig({ "naming.auto_append_ext": event.target.checked })
                      }
                    >
                      没写 {"{ext}"} 时自动补扩展名
                    </Checkbox>
                  </div>
                  <div style={rowStyle}>
                    <Text type="secondary" style={labelStyle}>
                      文件名最大字节数
                    </Text>
                    <InputNumber
                      key={`bytes-${String(configValues["naming.max_filename_bytes"])}`}
                      style={controlStyle}
                      min={32}
                      max={255}
                      defaultValue={Number(configValues["naming.max_filename_bytes"] ?? 240)}
                      onBlur={(event) => {
                        const value = Number((event.target as HTMLInputElement).value);
                        if (Number.isFinite(value) && value > 0) {
                          onUpdateConfig({ "naming.max_filename_bytes": value });
                        }
                      }}
                    />
                  </div>
                  <div style={rowStyle}>
                    <Text type="secondary" style={labelStyle}>
                      强制移除字符
                    </Text>
                    <Input
                      key={`forbidden-${String(configValues["naming.forbidden_chars"])}`}
                      style={controlStyle}
                      placeholder='默认 <>:"/\|?*'
                      defaultValue={String(configValues["naming.forbidden_chars"] ?? "")}
                      onBlur={(event) =>
                        onUpdateConfig({ "naming.forbidden_chars": event.target.value })
                      }
                      onPressEnter={(event) => (event.target as HTMLInputElement).blur()}
                    />
                  </div>
                  <div style={rowStyle}>
                    <Text type="secondary" style={labelStyle}>
                      撞名素材夹格式
                    </Text>
                    <Input
                      key={`suffix-${String(configValues["naming.special_folder_suffix"])}`}
                      style={controlStyle}
                      defaultValue={String(
                        configValues["naming.special_folder_suffix"] ?? "{name} {source_season}",
                      )}
                      onBlur={(event) =>
                        onUpdateConfig({ "naming.special_folder_suffix": event.target.value })
                      }
                      onPressEnter={(event) => (event.target as HTMLInputElement).blur()}
                    />
                  </div>
                  <div style={rowStyle}>
                    <Text type="secondary" style={labelStyle}>
                      默认季号
                    </Text>
                    <InputNumber
                      key={`season-${String(configValues["parse.default_season"])}`}
                      style={controlStyle}
                      min={0}
                      max={99}
                      defaultValue={Number(configValues["parse.default_season"] ?? 1)}
                      onBlur={(event) => {
                        const value = Number((event.target as HTMLInputElement).value);
                        if (Number.isFinite(value) && value >= 0) {
                          onUpdateConfig({ "parse.default_season": value });
                        }
                      }}
                    />
                  </div>
                  <div style={rowStyle}>
                    <Text type="secondary" style={labelStyle}>
                      特典归入第 0 季
                    </Text>
                    <Checkbox
                      style={{ flex: "1 1 190px", maxWidth: 280 }}
                      checked={Boolean(configValues["parse.special_season_zero"])}
                      onChange={(event) =>
                        onUpdateConfig({ "parse.special_season_zero": event.target.checked })
                      }
                    >
                      按 Season 0 处理（媒体库推荐）
                    </Checkbox>
                  </div>
                  <div style={rowStyle}>
                    <Text type="secondary" style={labelStyle}>
                      OVA 处理方式
                    </Text>
                    <Select
                      style={controlStyle}
                      value={String(configValues["parse.ova_policy"] ?? "move")}
                      onChange={(value) => onUpdateConfig({ "parse.ova_policy": value })}
                      options={[
                        { value: "move", label: "归到 Season 00 随路径模板移动" },
                        { value: "ignore", label: "原地跳过并写忽略标记" },
                      ]}
                    />
                  </div>
                  <div style={rowStyle}>
                    <Text type="secondary" style={labelStyle}>
                      多季同名素材夹
                    </Text>
                    <Select
                      style={controlStyle}
                      value={String(
                        configValues["execution.special_folder_conflict"] ?? "season",
                      )}
                      onChange={(value) =>
                        onUpdateConfig({ "execution.special_folder_conflict": value })
                      }
                      options={[
                        { value: "season", label: "加季号区分（推荐）" },
                        { value: "merge", label: "合并进同一个文件夹" },
                      ]}
                    />
                  </div>
                </div>
              ),
            },
          ]}
        />

        <Text type="secondary" style={{ fontSize: 12 }}>
          {Boolean(configValues["naming.preserve_structure"])
            ? "当前结构：目标目录 / 源目录的相对结构 / 新文件名"
            : `当前结构：目标目录 / 作品 (年份) / Season xx（特典用 ${String(
                configValues["naming.specials_dir"] ?? "Season 00",
              )}）`}
        </Text>
        <Text type="secondary" style={{ fontSize: 12 }}>
          改动实时生效；点上方「保存」可连同模板写入当前命名预设。
        </Text>
      </Space>
    </>
  );
}
