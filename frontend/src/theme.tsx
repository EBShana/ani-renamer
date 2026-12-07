import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { ConfigProvider, theme as antdTheme } from "antd";
import zhCN from "antd/locale/zh_CN";

export type ThemeMode = "system" | "light" | "dark";
export type ResolvedTheme = "light" | "dark";

const STORAGE_KEY = "ani.theme";

interface ThemeContextValue {
  mode: ThemeMode;
  resolved: ResolvedTheme;
  setMode: (mode: ThemeMode) => void;
}

const ThemeContext = createContext<ThemeContextValue>({
  mode: "system",
  resolved: "light",
  setMode: () => undefined,
});

function readMode(): ThemeMode {
  try {
    const saved = localStorage.getItem(STORAGE_KEY);
    if (saved === "light" || saved === "dark" || saved === "system") return saved;
  } catch {
    // 隐私模式等读不到 localStorage 时按跟随系统处理
  }
  return "system";
}

function systemDark(): boolean {
  return typeof window !== "undefined" && window.matchMedia
    ? window.matchMedia("(prefers-color-scheme: dark)").matches
    : false;
}

export function ThemeRoot({ children }: { children: ReactNode }) {
  const [mode, setModeState] = useState<ThemeMode>(readMode);
  const [system, setSystem] = useState<boolean>(systemDark);
  const resolved: ResolvedTheme = mode === "system" ? (system ? "dark" : "light") : mode;

  useEffect(() => {
    if (!window.matchMedia) return;
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const onChange = (event: MediaQueryListEvent) => setSystem(event.matches);
    setSystem(media.matches);
    media.addEventListener("change", onChange);
    return () => media.removeEventListener("change", onChange);
  }, []);

  useEffect(() => {
    document.documentElement.dataset.theme = resolved;
    document.documentElement.style.colorScheme = resolved;
  }, [resolved]);

  const setMode = (next: ThemeMode) => {
    setModeState(next);
    try {
      localStorage.setItem(STORAGE_KEY, next);
    } catch {
      // 存不下也不影响本次使用
    }
  };

  const themeConfig = useMemo(() => {
    const isDark = resolved === "dark";
    return {
      algorithm: isDark ? antdTheme.darkAlgorithm : antdTheme.defaultAlgorithm,
      token: {
        borderRadius: 8,
        borderRadiusLG: 12,
        borderRadiusSM: 6,
        fontSize: 13,
        colorPrimary: isDark ? "#6366f1" : "#4f46e5",
        colorInfo: isDark ? "#6366f1" : "#4f46e5",
        colorSuccess: isDark ? "#34d399" : "#10b981",
        colorWarning: isDark ? "#fbbf24" : "#f59e0b",
        colorError: isDark ? "#f87171" : "#ef4444",
        fontFamily:
          '"Inter", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif',
        ...(isDark
          ? {
              colorBgBase: "#0b0e14",
              colorBgLayout: "#0b0e14",
              colorBgContainer: "#131722",
              colorBgElevated: "#1a2030",
              colorFillAlter: "#171c29",
              colorFillQuaternary: "#171c29",
              colorBorder: "#2a3145",
              colorBorderSecondary: "#1f2536",
              colorText: "#f1f5f9",
              colorTextSecondary: "#94a3b8",
              colorTextTertiary: "#64748b",
              colorSplit: "#1f2536",
            }
          : {
              colorBgLayout: "#f4f6fa",
              colorBgContainer: "#ffffff",
              colorBgElevated: "#ffffff",
              colorFillAlter: "#f8fafc",
              colorFillQuaternary: "#f8fafc",
              colorBorder: "#d7deea",
              colorBorderSecondary: "#e6ebf3",
              colorText: "#0f172a",
              colorTextSecondary: "#475569",
              colorTextTertiary: "#94a3b8",
              colorSplit: "#e6ebf3",
            }),
      },
      components: {
        Card: {
          headerHeight: 44,
          headerHeightSM: 38,
          headerFontSize: 14,
          paddingLG: 16,
          paddingSM: 12,
        },
        Table: {
          headerBg: isDark ? "#171c29" : "#f8fafc",
          headerSplitColor: "transparent",
          cellPaddingBlockSM: 7,
          cellPaddingInlineSM: 10,
          rowHoverBg: isDark ? "rgba(99, 102, 241, 0.08)" : "rgba(79, 70, 229, 0.04)",
        },
        Button: {
          fontWeight: 500,
        },
        Modal: {
          borderRadiusLG: 14,
          paddingContentHorizontalLG: 20,
        },
        Collapse: {
          headerPadding: "8px 12px",
          contentPadding: "10px 12px",
        },
        Alert: {
          defaultPadding: "8px 12px",
        },
        Segmented: {
          trackBg: isDark ? "#1a2030" : "#eef2f8",
          itemSelectedBg: isDark ? "#262f45" : "#ffffff",
        },
      },
    };
  }, [resolved]);

  // 让 message / Modal.confirm 这类静态弹层也跟随当前主题
  useEffect(() => {
    ConfigProvider.config({
      holderRender: (children) => (
        <ConfigProvider locale={zhCN} theme={themeConfig}>
          {children}
        </ConfigProvider>
      ),
    });
  }, [themeConfig]);

  return (
    <ThemeContext.Provider value={{ mode, resolved, setMode }}>
      <ConfigProvider locale={zhCN} theme={themeConfig}>
        {children}
      </ConfigProvider>
    </ThemeContext.Provider>
  );
}

export function useTheme() {
  return useContext(ThemeContext);
}
