import type { ReaderSettings, ReaderTheme } from "../types";
import {
  READER_FONT_SIZE_MAX,
  READER_FONT_SIZE_MIN,
  READER_LINE_HEIGHT_MAX,
  READER_LINE_HEIGHT_MIN,
  READER_PAGE_MARGIN_MAX,
  READER_PAGE_MARGIN_MIN,
  READER_PARAGRAPH_SPACING_MAX,
  READER_PARAGRAPH_SPACING_MIN,
  normalizeReaderSettings,
  readerFontPercent,
} from "../core";
import { DEFAULT_READER_SETTINGS } from "../types";
import { ReaderPanel, ReaderSheet } from "./ReaderSheet";
import { ReaderIcon } from "./icons";

export interface SettingsSheetProps {
  open?: boolean;
  variant?: "panel" | "sheet";
  settings: ReaderSettings;
  onChange: (settings: ReaderSettings) => void;
  onClose?: () => void;
  onOpenDiagnostics?: () => void;
  onOpenSync?: () => void;
  syncSummary?: string;
  keepAwake?: boolean;
  onKeepAwakeChange?: (enabled: boolean) => void;
  className?: string;
}

const themes: Array<{ value: ReaderTheme; label: string }> = [
  { value: "paper", label: "纸白" },
  { value: "sepia", label: "米黄" },
  { value: "night", label: "夜墨" },
  { value: "system", label: "跟随系统" },
];

function RangeSetting({
  label,
  value,
  min,
  max,
  step,
  display,
  onChange,
}: {
  label: string;
  value: number;
  min: number;
  max: number;
  step: number;
  display: string;
  onChange: (value: number) => void;
}) {
  return (
    <label className="reader-setting-row">
      <span className="reader-setting-label">{label}</span>
      <span className="reader-setting-value">{display}</span>
      <input
        className="reader-range"
        type="range"
        min={min}
        max={max}
        step={step}
        value={value}
        onChange={(event) => onChange(Number(event.currentTarget.value))}
      />
    </label>
  );
}

function SettingsContent({ settings, onChange, onOpenDiagnostics, onOpenSync, syncSummary, keepAwake = false, onKeepAwakeChange }: Pick<SettingsSheetProps, "settings" | "onChange" | "onOpenDiagnostics" | "onOpenSync" | "syncSummary" | "keepAwake" | "onKeepAwakeChange">) {
  const update = (patch: Partial<ReaderSettings>) => onChange(normalizeReaderSettings({ ...settings, ...patch }));

  return (
    <div className="reader-settings">
      {onOpenSync ? (
        <button type="button" className="reader-sync-setting-entry" onClick={onOpenSync} aria-label="设备与同步">
          <span className="reader-sync-setting-icon" aria-hidden="true">
            <ReaderIcon name="sync" size={20} />
          </span>
          <span className="reader-sync-setting-copy">
            <strong>设备与同步</strong>
            <small>{syncSummary || "配对电脑，获取已有教程和资料"}</small>
          </span>
          <ReaderIcon name="chevron-right" size={18} />
        </button>
      ) : null}

      <fieldset className="reader-setting-group">
        <legend>主题</legend>
        <div className="reader-theme-grid" role="group" aria-label="主题">
          {themes.map((theme) => (
            <button
              key={theme.value}
              type="button"
              className="reader-theme-option"
              data-theme-swatch={theme.value}
              data-active={settings.theme === theme.value ? "true" : "false"}
              aria-pressed={settings.theme === theme.value}
              onClick={() => update({ theme: theme.value })}
            >
              <span className="reader-theme-swatch" aria-hidden="true" />
              <span>{theme.label}</span>
            </button>
          ))}
        </div>
      </fieldset>

      <fieldset className="reader-setting-group">
        <legend>字体</legend>
        <div className="reader-segmented" role="group" aria-label="字体">
          <button
            type="button"
            className="reader-segmented-item"
            data-active={settings.fontFamily === "serif" ? "true" : "false"}
            aria-pressed={settings.fontFamily === "serif"}
            onClick={() => update({ fontFamily: "serif" })}
          >
            衬线
          </button>
          <button
            type="button"
            className="reader-segmented-item reader-segmented-sans"
            data-active={settings.fontFamily === "sans" ? "true" : "false"}
            aria-pressed={settings.fontFamily === "sans"}
            onClick={() => update({ fontFamily: "sans" })}
          >
            黑体
          </button>
        </div>
      </fieldset>

      <div className="reader-setting-group">
        <RangeSetting
          label="字号"
          value={settings.fontSize}
          min={READER_FONT_SIZE_MIN}
          max={READER_FONT_SIZE_MAX}
          step={1}
          display={`${readerFontPercent(settings)}%`}
          onChange={(fontSize) => update({ fontSize })}
        />
        <RangeSetting
          label="行距"
          value={settings.lineHeight}
          min={READER_LINE_HEIGHT_MIN}
          max={READER_LINE_HEIGHT_MAX}
          step={0.05}
          display={settings.lineHeight.toFixed(2)}
          onChange={(lineHeight) => update({ lineHeight })}
        />
        <RangeSetting
          label="段落间距"
          value={settings.paragraphSpacing}
          min={READER_PARAGRAPH_SPACING_MIN}
          max={READER_PARAGRAPH_SPACING_MAX}
          step={0.05}
          display={`${settings.paragraphSpacing.toFixed(2)} em`}
          onChange={(paragraphSpacing) => update({ paragraphSpacing })}
        />
        <RangeSetting
          label="页边距"
          value={settings.pageMargin}
          min={READER_PAGE_MARGIN_MIN}
          max={READER_PAGE_MARGIN_MAX}
          step={2}
          display={`${settings.pageMargin} px`}
          onChange={(pageMargin) => update({ pageMargin })}
        />
      </div>

      {onKeepAwakeChange ? (
        <div className="reader-setting-group">
          <button
            type="button"
            className="reader-setting-row reader-keep-awake"
            role="switch"
            aria-checked={keepAwake}
            data-active={keepAwake ? "true" : "false"}
            onClick={() => onKeepAwakeChange(!keepAwake)}
          >
            <span className="reader-setting-label">屏幕常亮</span>
            <span className="reader-setting-value">{keepAwake ? "已开启" : "关闭"}</span>
          </button>
        </div>
      ) : null}

      <div className="reader-settings-actions">
        <button type="button" className="reader-quiet-button" onClick={() => onChange({ ...DEFAULT_READER_SETTINGS })}>
          恢复默认
        </button>
        {onOpenDiagnostics ? (
          <button type="button" className="reader-quiet-button" onClick={onOpenDiagnostics}>
            <ReaderIcon name="info" size={18} />
            设备信息
          </button>
        ) : null}
      </div>
    </div>
  );
}

export function SettingsSheet({
  open = true,
  variant = "sheet",
  settings,
  onChange,
  onClose,
  onOpenDiagnostics,
  onOpenSync,
  syncSummary,
  keepAwake,
  onKeepAwakeChange,
  className = "",
}: SettingsSheetProps) {
  const content = (
    <SettingsContent
      settings={settings}
      onChange={onChange}
      onOpenDiagnostics={onOpenDiagnostics}
      onOpenSync={onOpenSync}
      syncSummary={syncSummary}
      keepAwake={keepAwake}
      onKeepAwakeChange={onKeepAwakeChange}
    />
  );
  if (variant === "panel") {
    return (
      <ReaderPanel title="阅读设置" onClose={onClose} className={className}>
        {content}
      </ReaderPanel>
    );
  }
  return (
    <ReaderSheet open={open} title="阅读设置" onClose={onClose ?? (() => undefined)} className={className}>
      {content}
    </ReaderSheet>
  );
}
