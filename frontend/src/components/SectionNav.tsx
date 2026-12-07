import { useEffect, useState, type ReactNode } from "react";
import { Button } from "antd";

export interface SectionItem {
  id: string;
  label: string;
}

export interface PrimaryAction {
  label: string;
  hint: string;
  disabled?: boolean;
  loading?: boolean;
  onClick: () => void;
}

interface Props {
  items: SectionItem[];
  primaryAction?: PrimaryAction;
}

/** 页面左侧固定快捷轨：顶部是本页主按钮，下方是板块快速跳转；窄屏自动收成顶条。 */
export function SectionNav({ items, primaryAction }: Props) {
  const [active, setActive] = useState(items[0]?.id ?? "");
  const signature = items.map((item) => item.id).join(",");

  useEffect(() => {
    let rafId = 0;
    const pick = () => {
      rafId = 0;
      let current = items[0]?.id ?? "";
      for (const item of items) {
        const node = document.getElementById(item.id);
        if (!node) continue;
        if (node.getBoundingClientRect().top <= 140) current = item.id;
      }
      setActive((prev) => (prev === current ? prev : current));
    };
    const onScroll = () => {
      if (rafId) return;
      rafId = window.requestAnimationFrame(pick);
    };
    pick();
    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("resize", onScroll);
    return () => {
      if (rafId) window.cancelAnimationFrame(rafId);
      window.removeEventListener("scroll", onScroll);
      window.removeEventListener("resize", onScroll);
    };
  }, [signature]);

  if (items.length <= 1 && !primaryAction) return null;

  const jump = (id: string) => {
    document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  return (
    <aside className="ani-rail" aria-label="页面导航">
      {primaryAction && (
        <div className="ani-rail-cta">
          <Button
            type="primary"
            block
            loading={primaryAction.loading}
            disabled={primaryAction.disabled}
            onClick={primaryAction.onClick}
          >
            {primaryAction.label}
          </Button>
          <div className="ani-rail-hint">{primaryAction.hint}</div>
        </div>
      )}
      {items.length > 1 &&
        items.map((item) => (
          <div
            key={item.id}
            className={`ani-rail-item${item.id === active ? " is-active" : ""}`}
            onClick={() => jump(item.id)}
          >
            {item.label}
          </div>
        ))}
    </aside>
  );
}

/** 把全宽主内容和左侧固定快捷轨组合在一起。 */
export default function PageSections({
  items,
  primaryAction,
  children,
}: {
  items: SectionItem[];
  primaryAction?: PrimaryAction;
  children: ReactNode;
}) {
  return (
    <div className="ani-page-layout">
      <SectionNav items={items} primaryAction={primaryAction} />
      <div className="ani-page-main">{children}</div>
    </div>
  );
}
