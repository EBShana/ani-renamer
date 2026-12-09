import { useState, type ReactNode } from "react";
import {
  Alert,
  Button,
  Card,
  Checkbox,
  Input,
  List,
  Modal,
  Popconfirm,
  Space,
  Table,
  Typography,
  message,
} from "antd";
import {
  DeleteOutlined,
  EditOutlined,
  FolderOpenOutlined,
  PlusOutlined,
} from "@ant-design/icons";
import { api } from "../../api";
import type { DirectoryGroup } from "../../types";

const { Text } = Typography;

interface Props {
  groups: DirectoryGroup[];
  selected: string[];
  onSelectedChange: (next: string[]) => void;
  mediaRoot: string;
  groupsLocked: boolean;
  groupErrors: string[];
  loadError: string;
  onReloadGroups: (keepSelection?: boolean) => Promise<void>;
  actions: ReactNode;
}

/** 目录组列表、增删改弹窗与服务器目录浏览器。 */
export default function DirectoryGroupsCard({
  groups,
  selected,
  onSelectedChange,
  mediaRoot,
  groupsLocked,
  groupErrors,
  loadError,
  onReloadGroups,
  actions,
}: Props) {
  const [groupOpen, setGroupOpen] = useState(false);
  const [editing, setEditing] = useState<DirectoryGroup | null>(null);
  const [form, setForm] = useState({ name: "", source: "", target: "" });
  const [browseOpen, setBrowseOpen] = useState(false);
  const [browseTarget, setBrowseTarget] = useState<"source" | "target" | null>(null);
  const [browse, setBrowse] = useState<{
    root?: string;
    path: string;
    parent: string | null;
    entries: { name: string; path: string }[];
    error?: string;
  } | null>(null);
  const [browseInput, setBrowseInput] = useState("");

  const openBrowse = async (path?: string, target: "source" | "target" = "source") => {
    setBrowseTarget(target);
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

  const openGroup = (group?: DirectoryGroup) => {
    setEditing(group ?? null);
    setForm(
      group
        ? { name: group.name, source: group.source, target: group.target }
        : { name: "", source: "", target: "" },
    );
    setGroupOpen(true);
  };

  const saveGroup = async () => {
    if (!form.source.trim()) {
      message.warning("请填写源目录");
      return;
    }
    try {
      if (editing) {
        await api.updateGroup(editing.id, form);
      } else {
        await api.createGroup(form);
      }
      setGroupOpen(false);
      message.success("目录组已保存");
      await onReloadGroups(false);
    } catch (error) {
      message.error(`保存失败：${(error as Error).message}`);
    }
  };

  const removeGroup = async (group: DirectoryGroup) => {
    try {
      await api.deleteGroup(group.id);
      message.success(`已删除目录组「${group.name}」`);
      await onReloadGroups(false);
    } catch (error) {
      message.error(`删除失败：${(error as Error).message}`);
    }
  };

  return (
    <>
      <Card
        id="sec-groups"
        data-section
        size="small"
        title="1. 选择目录组（源目录 → 目标目录）"
        extra={
          <Space size={8} wrap>
            <Text type="secondary" style={{ fontSize: 12 }}>
              根目录：<span className="mono">{mediaRoot || "-"}</span>
            </Text>
            <Button
              size="small"
              icon={<PlusOutlined />}
              disabled={groupsLocked}
              onClick={() => openGroup()}
            >
              添加目录组
            </Button>
          </Space>
        }
      >
        <Text type="secondary" style={{ fontSize: 12 }}>
          每个目录组定义一对「从哪里扫描 + 输出到哪里」；组间互相独立、不能嵌套或重叠，禁止跨组移动。
        </Text>
        {loadError && <Alert type="error" showIcon message={loadError} style={{ marginTop: 10 }} />}
        {groupsLocked && (
          <Alert
            type="info"
            showIcon
            style={{ marginTop: 10 }}
            message="执行任务进行中，目录组暂时锁定"
            description="有任务正在执行或已暂停，完成后才能增删改目录组，避免组快照和实际文件对不上。"
          />
        )}
        {groupErrors.length > 0 && (
          <Alert
            type="warning"
            showIcon
            style={{ marginTop: 10 }}
            message="现有目录组存在问题，个别组扫描会失败"
            description={
              <Space direction="vertical" size={2}>
                {groupErrors.map((item, index) => (
                  <Text key={index} type="secondary" style={{ fontSize: 12 }}>
                    {item}
                  </Text>
                ))}
              </Space>
            }
          />
        )}
        <Table
          rowKey="id"
          size="small"
          style={{ marginTop: 10 }}
          pagination={false}
          locale={{ emptyText: "还没有目录组，点右上角「添加目录组」" }}
          dataSource={groups}
          columns={[
            {
              title: "扫描",
              width: 64,
              render: (_, record) => (
                <Checkbox
                  checked={selected.includes(record.id)}
                  onChange={(event) =>
                    onSelectedChange(
                      event.target.checked
                        ? [...selected, record.id]
                        : selected.filter((id) => id !== record.id),
                    )
                  }
                />
              ),
            },
            { title: "名称", dataIndex: "name", width: 160 },
            {
              title: "源目录",
              dataIndex: "source",
              render: (value: string) => <span className="mono">{value}</span>,
            },
            {
              title: "目标目录",
              dataIndex: "target",
              render: (value: string) => <span className="mono">{value}</span>,
            },
            {
              title: "操作",
              width: 140,
              render: (_, record) => (
                <Space size={4}>
                  <Button
                    size="small"
                    icon={<EditOutlined />}
                    disabled={groupsLocked}
                    onClick={() => openGroup(record)}
                  >
                    编辑
                  </Button>
                  <Popconfirm
                    title={`删除目录组「${record.name}」？`}
                    description="已有扫描结果会保留当时的组快照，不受影响；新扫描将不再包含这个组。"
                    okText="删除"
                    cancelText="取消"
                    disabled={groupsLocked}
                    onConfirm={() => void removeGroup(record)}
                  >
                    <Button size="small" danger icon={<DeleteOutlined />} disabled={groupsLocked} />
                  </Popconfirm>
                </Space>
              ),
            },
          ]}
        />
        <div>{actions}</div>
      </Card>

      <Modal
        title={editing ? "编辑目录组" : "添加目录组"}
        open={groupOpen}
        destroyOnClose
        onCancel={() => setGroupOpen(false)}
        onOk={() => void saveGroup()}
        okText="保存"
        cancelText="取消"
      >
        <Space direction="vertical" style={{ width: "100%" }} size={12}>
          <div>
            <Text type="secondary">名称</Text>
            <Input
              value={form.name}
              placeholder="例如 动画库"
              onChange={(event) => setForm({ ...form, name: event.target.value })}
            />
          </div>
          <div>
            <Text type="secondary">源目录（从这里扫描）</Text>
            <Space.Compact style={{ width: "100%" }}>
              <Input
                className="mono"
                value={form.source}
                placeholder={
                  mediaRoot === "/"
                    ? "例如 /mnt/115/downloads 或 /data/anime"
                    : `例如 ${mediaRoot || "/media"}/动画`
                }
                onChange={(event) => setForm({ ...form, source: event.target.value })}
              />
              <Button
                icon={<FolderOpenOutlined />}
                onClick={() => void openBrowse(form.source || mediaRoot, "source")}
              >
                浏览
              </Button>
            </Space.Compact>
          </div>
          <div>
            <Text type="secondary">目标目录（输出到这里，留空 = 与源目录相同）</Text>
            <Space.Compact style={{ width: "100%" }}>
              <Input
                className="mono"
                value={form.target}
                placeholder="留空表示和源目录相同"
                onChange={(event) => setForm({ ...form, target: event.target.value })}
              />
              <Button
                icon={<FolderOpenOutlined />}
                onClick={() => void openBrowse(form.target || mediaRoot, "target")}
              >
                浏览
              </Button>
            </Space.Compact>
          </div>
          <Alert
            type="info"
            showIcon
            message="组内会自动生成「作品 (年份)/Season xx」；组与组之间不允许目录嵌套或重叠。"
          />
        </Space>
      </Modal>

      <Modal
        title={browseTarget === "target" ? "选择目标文件夹" : "选择源文件夹"}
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
                if (browse) {
                  setForm((current) =>
                    browseTarget === "target"
                      ? { ...current, target: browse.path }
                      : { ...current, source: browse.path },
                  );
                  setBrowseOpen(false);
                }
              }}
            >
              使用当前目录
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
                placeholder="输入本机绝对路径后按回车跳转，例如 /mnt/115"
                onChange={(event) => setBrowseInput(event.target.value)}
                onPressEnter={() =>
                  void openBrowse(browseInput.trim() || undefined, browseTarget ?? "source")
                }
              />
              <Button
                size="small"
                onClick={() =>
                  void openBrowse(browseInput.trim() || undefined, browseTarget ?? "source")
                }
              >
                跳转
              </Button>
            </Space.Compact>
            <Space size={6} wrap>
              <Button
                size="small"
                disabled={!browse?.parent}
                onClick={() =>
                  void openBrowse(browse?.parent ?? undefined, browseTarget ?? "source")
                }
              >
                上一级
              </Button>
              <Button
                size="small"
                disabled={!browse || browse.path === (browse.root || mediaRoot)}
                onClick={() =>
                  void openBrowse(browse?.root || mediaRoot || undefined, browseTarget ?? "source")
                }
              >
                根目录 ({browse?.root || mediaRoot || "/"})
              </Button>
              <Text className="mono" type="secondary" style={{ fontSize: 12 }}>
                当前：{browse?.path}
              </Text>
            </Space>
            <div style={{ maxHeight: 380, overflowY: "auto" }}>
              <List
                size="small"
                bordered
                dataSource={browse?.entries ?? []}
                locale={{ emptyText: "没有子文件夹" }}
                renderItem={(entry) => (
                  <List.Item
                    style={{ cursor: "pointer" }}
                    onClick={() => void openBrowse(entry.path, browseTarget ?? "source")}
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
    </>
  );
}
