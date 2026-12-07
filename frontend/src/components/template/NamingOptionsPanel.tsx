import { Checkbox, Collapse, Divider, Input, InputNumber, Select, Space, Typography } from "antd";

const { Text } = Typography;

interface Props {
  configValues: Record<string, unknown>;
  onUpdateConfig: (patch: Record<string, unknown>) => void;
}

/** 命名与目录摆放选项（随命名预设保存）。 */
export default function NamingOptionsPanel({ configValues, onUpdateConfig }: Props) {
  return (
    <>
      <Divider style={{ margin: "16px 0 4px" }}>
        <Text type="secondary" style={{ fontSize: 12 }}>
          命名选项（随命名预设保存）
        </Text>
      </Divider>
      <Space direction="vertical" size={10} style={{ width: "100%" }}>
        <Space wrap>
          <Text type="secondary" style={{ width: 170 }}>
            特典目录叫什么（Season 00）
          </Text>
          <Input
            key={`specials-${String(configValues["naming.specials_dir"])}`}
            style={{ width: 220 }}
            defaultValue={String(configValues["naming.specials_dir"] ?? "Season 00")}
            onBlur={(event) => onUpdateConfig({ "naming.specials_dir": event.target.value })}
            onPressEnter={(event) => (event.target as HTMLInputElement).blur()}
          />
          <Text type="secondary" style={{ fontSize: 12 }}>
            默认 Season 00，主流媒体库推荐
          </Text>
        </Space>
        <Checkbox
          checked={Boolean(configValues["naming.preserve_structure"])}
          onChange={(event) =>
            onUpdateConfig({ "naming.preserve_structure": event.target.checked })
          }
        >
          保留原目录结构（只重命名文件，不生成作品和季目录）
        </Checkbox>
        <Space wrap>
          <Text type="secondary" style={{ width: 170 }}>
            电影目录布局
          </Text>
          <Select
            style={{ width: 220 }}
            value={String(configValues["naming.movie_layout"] ?? "folder")}
            onChange={(value) => onUpdateConfig({ "naming.movie_layout": value })}
            options={[
              { value: "folder", label: "放在作品文件夹内" },
              { value: "special", label: "放进特典季目录" },
            ]}
          />
        </Space>
        <Space wrap>
          <Text type="secondary" style={{ width: 170 }}>
            特典视频
          </Text>
          <Select
            style={{ width: 360 }}
            value={String(configValues["execution.special_video_policy"] ?? "root")}
            onChange={(value) => onUpdateConfig({ "execution.special_video_policy": value })}
            options={[
              { value: "root", label: "整目录带走（内部不改名）" },
              { value: "season", label: "进 Season 00 按特典模板改名" },
            ]}
          />
        </Space>

        <Collapse
          ghost
          size="small"
          items={[
            {
              key: "more-naming",
              label: <Text type="secondary">更多命名选项 ▾</Text>,
              children: (
                <Space direction="vertical" size={8} style={{ width: "100%" }}>
                  <Space wrap>
                    <Text type="secondary" style={{ width: 170 }}>
                      字幕处理方式
                    </Text>
                    <Select
                      style={{ width: 220 }}
                      value={String(configValues["naming.subtitle_mode"] ?? "follow")}
                      onChange={(value) => onUpdateConfig({ "naming.subtitle_mode": value })}
                      options={[
                        { value: "follow", label: "跟随视频重命名（保留语言后缀）" },
                        { value: "keep", label: "保持原字幕文件名" },
                      ]}
                    />
                  </Space>
                  <Space wrap>
                    <Text type="secondary" style={{ width: 170 }}>
                      自动补全扩展名
                    </Text>
                    <Checkbox
                      checked={Boolean(configValues["naming.auto_append_ext"])}
                      onChange={(event) =>
                        onUpdateConfig({ "naming.auto_append_ext": event.target.checked })
                      }
                    >
                      模板没写 {"{ext}"} 时自动补上原扩展名
                    </Checkbox>
                  </Space>
                  <Space wrap>
                    <Text type="secondary" style={{ width: 170 }}>
                      文件名最大字节数
                    </Text>
                    <InputNumber
                      key={`bytes-${String(configValues["naming.max_filename_bytes"])}`}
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
                  </Space>
                  <Space wrap>
                    <Text type="secondary" style={{ width: 170 }}>
                      强制移除字符
                    </Text>
                    <Input
                      key={`forbidden-${String(configValues["naming.forbidden_chars"])}`}
                      style={{ width: 260 }}
                      defaultValue={String(configValues["naming.forbidden_chars"] ?? "")}
                      onBlur={(event) =>
                        onUpdateConfig({ "naming.forbidden_chars": event.target.value })
                      }
                      onPressEnter={(event) => (event.target as HTMLInputElement).blur()}
                    />
                    <Text type="secondary" style={{ fontSize: 12 }}>
                      默认 &lt;&gt;:&quot;/\\|?*
                    </Text>
                  </Space>
                  <Space wrap>
                    <Text type="secondary" style={{ width: 170 }}>
                      撞名素材文件夹命名格式
                    </Text>
                    <Input
                      key={`suffix-${String(configValues["naming.special_folder_suffix"])}`}
                      style={{ width: 260 }}
                      defaultValue={String(
                        configValues["naming.special_folder_suffix"] ?? "{name} {source_season}",
                      )}
                      onBlur={(event) =>
                        onUpdateConfig({ "naming.special_folder_suffix": event.target.value })
                      }
                      onPressEnter={(event) => (event.target as HTMLInputElement).blur()}
                    />
                  </Space>
                  <Space wrap>
                    <Text type="secondary" style={{ width: 170 }}>
                      默认季号
                    </Text>
                    <InputNumber
                      key={`season-${String(configValues["parse.default_season"])}`}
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
                    <Text type="secondary" style={{ fontSize: 12 }}>
                      认不出季信息时用这个
                    </Text>
                  </Space>
                  <Space wrap>
                    <Text type="secondary" style={{ width: 170 }}>
                      特典归入第 0 季
                    </Text>
                    <Checkbox
                      checked={Boolean(configValues["parse.special_season_zero"])}
                      onChange={(event) =>
                        onUpdateConfig({ "parse.special_season_zero": event.target.checked })
                      }
                    >
                      特典按 Season 0 处理，便于媒体库识别
                    </Checkbox>
                  </Space>
                  <Space wrap>
                    <Text type="secondary" style={{ width: 170 }}>
                      OVA 处理方式
                    </Text>
                    <Select
                      style={{ width: 260 }}
                      value={String(configValues["parse.ova_policy"] ?? "move")}
                      onChange={(value) => onUpdateConfig({ "parse.ova_policy": value })}
                      options={[
                        { value: "move", label: "归到 Season 00 随路径模板移动" },
                        { value: "ignore", label: "原地跳过并写忽略标记" },
                      ]}
                    />
                  </Space>
                  <Space wrap>
                    <Text type="secondary" style={{ width: 170 }}>
                      多季同名素材文件夹
                    </Text>
                    <Select
                      style={{ width: 260 }}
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
                  </Space>
                </Space>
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
          这里的改动会立刻生效；点上方「保存」后会连同当前值写回这份命名预设，
          「和预设一致 / 已修改」只算模板和这些命名选项，不算工作流设置。
        </Text>
      </Space>
    </>
  );
}
