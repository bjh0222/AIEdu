import { useEffect, useId, useRef, type ReactNode } from "react";
import { ReaderIcon } from "./icons";

const focusableSelector = [
  "button:not([disabled])",
  "a[href]",
  "input:not([disabled])",
  "select:not([disabled])",
  "textarea:not([disabled])",
  "[tabindex]:not([tabindex='-1'])",
].join(",");

interface ReaderSheetProps {
  open: boolean;
  title: string;
  onClose: () => void;
  children: ReactNode;
  className?: string;
  footer?: ReactNode;
}

export function ReaderSheet({ open, title, onClose, children, className = "", footer }: ReaderSheetProps) {
  const titleId = useId();
  const surfaceRef = useRef<HTMLDivElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const onCloseRef = useRef(onClose);

  useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);

  useEffect(() => {
    if (!open) return;
    const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";

    const frame = window.requestAnimationFrame(() => {
      const initial = surfaceRef.current?.querySelector<HTMLElement>("[data-reader-autofocus]") ?? closeRef.current;
      initial?.focus({ preventScroll: true });
    });

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onCloseRef.current();
        return;
      }
      if (event.key !== "Tab") return;
      const surface = surfaceRef.current;
      if (!surface) return;
      const focusable = Array.from(surface.querySelectorAll<HTMLElement>(focusableSelector)).filter(
        (element) => element.offsetParent !== null || element === document.activeElement,
      );
      if (focusable.length === 0) {
        event.preventDefault();
        surface.focus();
        return;
      }
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };

    document.addEventListener("keydown", handleKeyDown);
    return () => {
      window.cancelAnimationFrame(frame);
      document.removeEventListener("keydown", handleKeyDown);
      document.body.style.overflow = previousOverflow;
      previousFocus?.focus({ preventScroll: true });
    };
  }, [open]);

  if (!open) return null;

  return (
    <div
      className="reader-sheet-layer"
      onMouseDown={(event) => {
        if (event.currentTarget === event.target) onClose();
      }}
    >
      <div
        ref={surfaceRef}
        className={`reader-sheet ${className}`.trim()}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
      >
        <div className="reader-sheet-handle" aria-hidden="true" />
        <header className="reader-sheet-header">
          <h2 id={titleId}>{title}</h2>
          <button ref={closeRef} type="button" className="reader-icon-button" onClick={onClose} aria-label="关闭">
            <ReaderIcon name="close" />
          </button>
        </header>
        <div className="reader-sheet-body">{children}</div>
        {footer ? <footer className="reader-sheet-footer">{footer}</footer> : null}
      </div>
    </div>
  );
}

interface ReaderPanelProps {
  title: string;
  onClose?: () => void;
  children: ReactNode;
  className?: string;
  actions?: ReactNode;
}

export function ReaderPanel({ title, onClose, children, className = "", actions }: ReaderPanelProps) {
  const titleId = useId();
  return (
    <section className={`reader-panel ${className}`.trim()} aria-labelledby={titleId}>
      <header className="reader-panel-header">
        <h2 id={titleId}>{title}</h2>
        <div className="reader-panel-actions">
          {actions}
          {onClose ? (
            <button type="button" className="reader-icon-button" onClick={onClose} aria-label="收起辅助面板">
              <ReaderIcon name="chevron-right" />
            </button>
          ) : null}
        </div>
      </header>
      <div className="reader-panel-body">{children}</div>
    </section>
  );
}
